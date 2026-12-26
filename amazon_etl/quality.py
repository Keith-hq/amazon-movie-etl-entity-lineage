"""Independent warehouse checks and fail-closed publication of review data."""
from __future__ import annotations
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
from .ingest import connect

BASELINE = {"reviews": 7911684, "products": 253059, "users": 889176}
CRAWL_STATES = {"success", "not_found", "blocked", "timeout", "parse_failed", "not_collected"}
CLASSIFICATIONS = {"movie", "non_movie", "collection", "series", "concert_other", "uncertain"}


def scalar(db, sql, args=()):
    return db.execute(sql, args).fetchone()[0]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    temporary.replace(path)


def table_exists(db, name):
    return bool(scalar(db, "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def validate_source_audit(source_audit, files, counts, count_read):
    """Bind an independent census to this database and the actual compressed file."""
    evidence = {"passed": False, "path": str(Path(source_audit).resolve()) if source_audit else None, "errors": []}
    errors = evidence["errors"]
    if not source_audit:
        errors.append("Independent source census JSON is required for production certification")
        return evidence
    try:
        audit_path = Path(source_audit)
        raw = audit_path.read_bytes()
        report = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(report, dict):
            raise ValueError("Source census must be a JSON object")
        evidence["sha256"] = hashlib.sha256(raw).hexdigest()
        evidence["census"] = report
        for name in ("certification_ready", "gzip_crc_verified", "official_baseline_matches"):
            if report.get(name) is not True:
                errors.append(f"Source census {name} must be true")
        if report.get("sample_only") or report.get("not_full_corpus"):
            errors.append("A sample census cannot certify production")
        for name in ("blank_product_ids", "blank_user_ids"):
            if report.get(name) is not False:
                errors.append(f"Source census {name} must be false")
        if type(report.get("malformed_blocks")) is not int or report["malformed_blocks"] != 0 or report.get("malformed_examples") != []:
            errors.append("Source census contains malformed blocks or lacks complete anomaly evidence")
        independent = report.get("counts", {})
        actual = dict(counts, reviews=count_read)
        for name, expected_count in BASELINE.items():
            if type(independent.get(name)) is not int or independent.get(name) != expected_count or independent.get(name) != actual[name]:
                errors.append(f"Source census {name} differs from the official baseline or actual database")
        if report.get("official_baseline") != BASELINE:
            errors.append("Source census official baseline differs from the configured official values")
        required = {"product/productId", "review/userId", "review/profileName", "review/helpfulness", "review/score", "review/time", "review/summary", "review/text"}
        fields = report.get("field_counts", {})
        if set(fields) != required or any(type(value) is not int or value != count_read for value in fields.values()):
            errors.append("Independent eight-field counts do not equal the database source record count")
        if len(files) != 1:
            errors.append("Official census certification requires exactly one registered source file")
        else:
            source = files[0]
            digest = report.get("sha256")
            if not isinstance(digest, str) or len(digest) != 64 or digest != source["sha256"]:
                errors.append("Source census SHA-256 differs from the database source identity")
            if type(report.get("bytes")) is not int or report.get("bytes") != source["bytes"]:
                errors.append("Source census byte length differs from the database source identity")
            path = Path(source["path"])
            report_source = report.get("source")
            if not isinstance(report_source, str) or Path(report_source).resolve() != path.resolve():
                errors.append("Source census path differs from the registered source path")
            stat_before = path.stat()
            if stat_before.st_size != source["bytes"]:
                errors.append("Current compressed source byte length differs from the database")
            with path.open("rb") as stream:
                current_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            stat_after = path.stat()
            if (stat_before.st_size, stat_before.st_mtime_ns) != (stat_after.st_size, stat_after.st_mtime_ns):
                errors.append("Current source changed during evidence verification")
            if current_hash != source["sha256"] or current_hash != digest:
                errors.append("Current compressed source SHA-256 differs from the census/database")
            evidence["actual_source_sha256"] = current_hash
            try:
                with gzip.open(path, "rb") as stream:
                    stream.read(1)
                    while stream.read(4 * 1024 * 1024):
                        pass
            except (OSError, EOFError) as exc:
                errors.append(f"Current source gzip CRC/footer verification failed: {type(exc).__name__}: {exc}")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        errors.append(f"Source census evidence could not be validated: {type(exc).__name__}: {exc}")
    evidence["passed"] = not errors
    return evidence


def quality(db_path, output=None, *, full_integrity=False, expected=None, source_audit=None):
    """Report actual counts. A sample can never pass the official full-data gate."""
    baseline = BASELINE if expected is None else expected
    db = connect(db_path)
    try:
        # Full audits traverse large text-key indexes; keep a bounded cache
        # larger than the ingestion cache to avoid repeated random reads.
        db.execute("PRAGMA cache_size=-2097152")
        # EXCEPT uses a temporary B-tree. Give its file-backed page cache an
        # explicit 2 GiB ceiling instead of the tiny default on full corpora.
        db.execute("PRAGMA temp.cache_size=-2097152")
        db.execute("BEGIN")
        checks = []
        def check(name, passed, details=None):
            checks.append({"name": name, "passed": bool(passed), "details": details})
        integrity = [row[0] for row in db.execute("PRAGMA integrity_check" if full_integrity else "PRAGMA quick_check")]
        check("sqlite_integrity", integrity == ["ok"], integrity)
        fk_errors = [tuple(row) for row in db.execute("PRAGMA foreign_key_check")]
        check("foreign_keys", not fk_errors, fk_errors[:100])
        counts = {key: scalar(db, f"SELECT COUNT(*) FROM {table}") for key,table in
                  [("reviews","review"),("products","product"),("users","reviewer"),
                   ("logical_reviews","logical_review"),("quarantine","quarantine"),("review_mapping","review_mapping"),
                   ("quality_issues","quality_issue")]}
        files = [dict(row) for row in db.execute("SELECT * FROM source_file")]
        checkpoint = [dict(row) for row in db.execute("SELECT * FROM ingest_checkpoint")]
        count_read = sum(row["record_count"] for row in files)
        check("record_accounting", count_read == counts["reviews"]+counts["quarantine"],
              {"read":count_read,"valid":counts["reviews"],"quarantine":counts["quarantine"]})
        check("all_sources_complete", bool(files) and all(row["status"] == "complete" and row["gzip_verified"] == 1 for row in files))
        check("no_duplicate_source_ids", scalar(db,"SELECT COUNT(*) FROM (SELECT file_id,record_number FROM review GROUP BY file_id,record_number HAVING COUNT(*)>1)") == 0)
        check("mapping_complete", counts["reviews"] == counts["review_mapping"])
        # Exact set differences avoid millions of random lookups into the large
        # text-bearing review table. They preserve the zero-error predicates.
        check("mapping_consistent", scalar(db,"SELECT COUNT(*) FROM (SELECT source_review_id,logical_review_id FROM review NOT INDEXED EXCEPT SELECT source_review_id,logical_review_id FROM review_mapping NOT INDEXED ORDER BY 1,2)") == 0)
        check("no_cross_product_dedup", scalar(db,"SELECT COUNT(*) FROM (SELECT logical_review_id,product_id FROM review NOT INDEXED EXCEPT SELECT logical_review_id,product_id FROM logical_review NOT INDEXED ORDER BY 1,2)") == 0)
        check("no_orphan_canonical_review", scalar(db,"SELECT COUNT(*) FROM (SELECT canonical_source_review_id,logical_review_id FROM logical_review NOT INDEXED EXCEPT SELECT source_review_id,logical_review_id FROM review NOT INDEXED ORDER BY 1,2)") == 0)
        check("no_record_in_both_valid_and_quarantine", scalar(db,"SELECT COUNT(*) FROM quarantine q JOIN review r USING(source_review_id)") == 0)
        domains = dict(db.execute("""SELECT
            COALESCE(SUM(CASE WHEN score<1 OR score>5 OR score IS NULL THEN 1 ELSE 0 END),0) AS score_domain,
            COALESCE(SUM(CASE WHEN helpful_votes<0 OR total_votes<helpful_votes OR (helpful_votes IS NULL)<>(total_votes IS NULL) THEN 1 ELSE 0 END),0) AS helpfulness_domain,
            COALESCE(SUM(CASE WHEN review_time IS NOT NULL AND (review_time_utc IS NULL OR review_time_utc NOT LIKE '%+00:00') THEN 1 ELSE 0 END),0) AS utc_semantics,
            COALESCE(SUM(CASE WHEN raw_end_offset<=raw_start_offset OR raw_end_line<raw_start_line THEN 1 ELSE 0 END),0) AS raw_locator,
            MIN(review_time_utc) AS earliest, MAX(review_time_utc) AS latest
            FROM review""").fetchone())
        for name in ("score_domain", "helpfulness_domain", "utc_semantics", "raw_locator"):
            check(name, domains[name] == 0)
        for row in files:
            cid = next((c for c in checkpoint if c["file_id"] == row["file_id"]), None)
            check("checkpoint_"+row["file_id"][:12], cid is not None and cid["record_number"] == row["record_count"])
        distribution = {row[0]:row[1] for row in db.execute("SELECT crawl_status,COUNT(*) FROM product GROUP BY crawl_status")}
        categories = {row[0]:row[1] for row in db.execute("SELECT classification,COUNT(*) FROM product GROUP BY classification")}
        check("crawl_states_exhaustive", sum(distribution.values()) == counts["products"] and set(distribution) <= CRAWL_STATES, distribution)
        check("classification_states", sum(categories.values()) == counts["products"] and set(categories) <= CLASSIFICATIONS, categories)
        check("uncollected_has_reason", scalar(db,"SELECT COUNT(*) FROM product WHERE crawl_status='not_collected' AND (crawl_reason IS NULL OR trim(crawl_reason)='')") == 0)
        # The official review total counts input records, including retained quarantine.
        baseline_actual=dict(counts,reviews=count_read)
        baseline_results = {key:{"expected":value,"actual":baseline_actual[key],"matches":baseline_actual[key] == value} for key,value in baseline.items()}
        audit_evidence = None
        if expected is None:
            audit_evidence = validate_source_audit(source_audit, files, counts, count_read)
            check("independent_source_census", audit_evidence["passed"], audit_evidence["errors"])
        raw_ready = all(item["passed"] for item in checks) and all(item["matches"] for item in baseline_results.values())
        entity = {}
        if table_exists(db,"movie"):
            for name in ("movie","person","product_movie","movie_person","field_assertion","field_selection","merge_decision","source_record"):
                if table_exists(db,name):entity[name] = scalar(db,f"SELECT COUNT(*) FROM {name}")
            entity_checks = []
            def entity_check(name, errors):
                entity_checks.append({"name":name,"passed":errors == 0,"errors":errors})
            entity_check("normalized_assertions_have_parents",scalar(db,"SELECT COUNT(*) FROM field_assertion a WHERE stage='normalized' AND NOT EXISTS(SELECT 1 FROM assertion_edge e WHERE e.child_assertion_id=a.assertion_id)"))
            entity_check("current_selection_matches_candidate",scalar(db,"SELECT COUNT(*) FROM field_selection s JOIN field_assertion a ON a.assertion_id=s.selected_assertion_id WHERE s.is_current=1 AND (s.entity_type<>a.entity_type OR s.entity_id<>a.entity_id OR s.field_name<>a.field_name OR s.normalized_value<>a.normalized_value)"))
            for kind,fields in [("movie",["title","original_title","release_year","release_date","release_precision","release_region","release_type","date_semantics","imdb_id"]),("person",["canonical_name","external_id"])]:
                for field in fields:
                    entity_check(f"{kind}_{field}_has_lineage",scalar(db,f"SELECT COUNT(*) FROM {kind} e WHERE {field} IS NOT NULL AND NOT EXISTS(SELECT 1 FROM field_selection s WHERE s.entity_type=? AND s.entity_id=e.{kind}_id AND s.field_name=? AND s.is_current=1 AND s.selected_assertion_id IS NOT NULL)",(kind,field)))
            entity_check("no_fixture_in_production",scalar(db,"SELECT COUNT(*) FROM source_record WHERE source_kind IN ('fixture','synthetic_fixture')") if baseline == BASELINE else 0)
            entity_check("year_not_fabricated_to_date",scalar(db,"SELECT COUNT(*) FROM movie WHERE release_precision='year' AND release_date IS NOT NULL"))
            entity_check("release_semantics_not_product_date",scalar(db,"SELECT COUNT(*) FROM movie WHERE release_date IS NOT NULL AND (date_semantics IS NULL OR date_semantics IN ('product_release','dvd_release','edition_release'))"))
            entity["checks"] = entity_checks
            entity["human_evaluation_status"] = "pending_independent_human_labels"
            entity["production_approved"] = False
        report = {"generated_at":datetime.now(timezone.utc).isoformat(),"db":str(Path(db_path).resolve()),
                  "scope":"production_full_corpus" if expected is None else "explicit_test_baseline",
                  "counts": counts,"baseline":baseline_results,"checks":checks,"source_files":files,
                  "duplicate_reviews": counts["reviews"]-counts["logical_reviews"],
                  "crawl_status":distribution,"classification":categories,
                  "review_time_range":{name:domains[name] for name in ("earliest", "latest")},
                  "raw_review_release_ready":raw_ready,"entity":entity,"independent_source_audit":audit_evidence,
                  "limitations":["Raw review certification does not certify movie or person matching.",
                                 "An official count mismatch blocks publication; no count is adjusted to fit a target.",
                                 "Independent human entity evaluation is mandatory before integrated entities are approved."]}
        if output:write_json(output, report)
        return report
    finally:
        db.close()


def export_products(db_path, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    db = connect(db_path)
    try:
        with (output/"product_manifest.csv").open("w",encoding="utf-8-sig",newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["product_id","url","crawl_status","crawl_reason","classification"])
            for row in db.execute("SELECT product_id,crawl_status,crawl_reason,classification FROM product ORDER BY product_id"):
                writer.writerow([row[0],"https://www.amazon.com/dp/"+row[0],*row[1:]])
        schema = "\n\n".join(row[0]+";" for row in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name"))
        (output/"warehouse_schema.sql").write_text(schema,encoding="utf-8")
    finally:db.close()
    return {"product_manifest":str(output/"product_manifest.csv")}


def release_reviews(db_path, output, *, source_audit=None):
    """Publish an immutable verified snapshot. No fixture/test bypass is exposed."""
    output = Path(output)
    report = quality(db_path, full_integrity=True, source_audit=source_audit)
    if not report["raw_review_release_ready"]:
        raise ValueError("Full review release rejected: official corpus baseline or integrity check failed")
    if output.exists():
        raise FileExistsError("Release path already exists; choose a new version")
    output.mkdir(parents=True)
    source = connect(db_path)
    target = sqlite3.connect(output/"reviews.sqlite")
    try:source.backup(target, pages=4096)
    finally:
        target.close()
        source.close()
    # Verify the copied database, not merely the live source.
    # Preserve the exact census used for this immutable release.
    (output/"source_audit.json").write_bytes(Path(source_audit).read_bytes())
    verified = quality(output/"reviews.sqlite", output/"quality.json", full_integrity=True, source_audit=output/"source_audit.json")
    if not verified["raw_review_release_ready"]:
        raise ValueError("Copied release failed quality verification")
    from .download import sha256_file
    manifest = {"version":"1.0.0","created_at":datetime.now(timezone.utc).isoformat(),
                "scope":"Raw reviews and exact-duplicate mapping only; entities not certified",
                "database":"reviews.sqlite","sha256":sha256_file(output/"reviews.sqlite"),
                "bytes":(output/"reviews.sqlite").stat().st_size,
                "source_files":[{k:r[k] for k in ("sha256","bytes","url","encoding","record_count")} for r in verified["source_files"]],
                "counts":verified["counts"],"read_only_usage":"sqlite3.connect('file:reviews.sqlite?mode=ro', uri=True)"}
    manifest["source_audit"] = {"path": "source_audit.json", "sha256": verified["independent_source_audit"]["sha256"]}
    write_json(output/"manifest.json",manifest)
    export_products(output/"reviews.sqlite",output)
    return manifest
