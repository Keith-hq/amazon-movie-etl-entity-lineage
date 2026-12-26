"""Finish and verify the real warehouse after the full review import completes."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amazon_etl.__main__ import init, integrate_batches
from amazon_etl.crawl_import import audit_source, import_pilot, readonly
from amazon_etl.coverage import coverage
from amazon_etl.entities import audit_entities, finalize_ucsd_feed, integrate
from amazon_etl.ingest import ingest
from amazon_etl.metadata import import_ucsd
from amazon_etl.quality import BASELINE, export_products, quality, release_reviews, validate_source_audit, write_json


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def run_queries(db_path):
    """Execute all seven delivered SQL examples against the real warehouse."""
    with closing(readonly(Path(db_path))) as db:
        db.execute("PRAGMA cache_size=-2097152")
        db.execute("PRAGMA temp.cache_size=-2097152")
        movie = db.execute("SELECT movie_id FROM current_product_movie GROUP BY movie_id ORDER BY COUNT(DISTINCT product_id) DESC,movie_id LIMIT 1").fetchone()
        person = db.execute("SELECT person_id FROM current_movie_person WHERE role='director' ORDER BY person_id LIMIT 1").fetchone()
        review = db.execute("SELECT r.source_review_id,r.product_id FROM current_product_movie pm JOIN review r USING(product_id) ORDER BY pm.product_id,r.record_number LIMIT 1").fetchone()
        if not (movie and person and review):
            raise ValueError("Real work, director and associated review evidence is required")
        bindings = dict(movie_id=movie[0], person_id=person[0], field_name="title",
                        source_review_id=review[0], product_id=review[1])
        sql = (ROOT / "sql/queries.sql").read_text(encoding="utf-8")
        statements = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--")).split(";")
        queries = []
        for query in (query.strip() for query in statements if query.strip()):
            started = time.monotonic()
            print(json.dumps(dict(query_number=len(queries) + 1, status="running")), flush=True)
            count, samples, digest = 0, [], hashlib.sha256()
            for row in db.execute(query, bindings):
                value = dict(row)
                if count < 3:
                    samples.append(value)
                digest.update(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n")
                count += 1
            queries.append(dict(query_number=len(queries) + 1, executed=True, row_count=count,
                                sample=samples, returned_rows_sha256=digest.hexdigest()))
            print(json.dumps(dict(query_number=len(queries), status="complete", row_count=count,
                                  elapsed_s=round(time.monotonic()-started, 2))), flush=True)
    if len(queries) != 7 or any(queries[index]["row_count"] == 0 for index in (0, 1, 3, 4, 5, 6)):
        raise ValueError("SQL acceptance did not return required real results")
    return dict(passed=True, db=str(Path(db_path).resolve()), bindings=bindings, queries=queries,
                note="Entity-derived scores are exploratory until independent human acceptance.")


def prepare_real_evidence(evidence_input, products):
    """Validate supplemental source bytes before any warehouse mutation."""
    inputs = [Path(p) for p in evidence_input] if isinstance(evidence_input, (list, tuple)) else [Path(evidence_input)]
    evidence = [json.loads(line) for path in inputs for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    accepted, excluded = [], set()
    for row in evidence:
        if not isinstance(row, dict) or not isinstance(row.get("product_id"), str) or not row["product_id"].strip():
            raise ValueError("Real evidence requires an object with a nonempty product_id")
        if row["product_id"] not in products:
            excluded.add(row["product_id"])
            continue
        if row.get("synthetic") or row.get("source_kind") not in {"ucsd_amazon_metadata", "imdb_dataset"}:
            raise ValueError("Real evidence contains synthetic or unexpected source provenance")
        for field in ("source_id", "url", "snapshot_path", "snapshot_sha256", "acquired_at"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError("Real evidence is missing " + field)
        acquired = datetime.fromisoformat(row["acquired_at"].replace("Z", "+00:00"))
        if acquired.tzinfo is None:
            raise ValueError("Real evidence acquired_at requires a timezone")
        with Path(row["snapshot_path"]).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["snapshot_sha256"].lower():
                raise ValueError("Real source snapshot changed: " + row["source_id"])
        accepted.append(row)
    if not accepted:
        raise ValueError("No real entity evidence belongs to the review inventory")
    membership = dict(input=str(inputs[0]) if len(inputs)==1 else [str(p) for p in inputs], input_rows=len(evidence), accepted_rows=len(accepted),
                      accepted_products=len({row["product_id"] for row in accepted}), excluded_products=sorted(excluded),
                      reason="No new product IDs may be introduced by supplemental entity evidence.")
    return accepted, membership


def preflight(config, phase):
    """Fail before writes if raw certification or supplemental evidence is invalid."""
    if phase not in {"integrate", "verify", "release"}:
        raise ValueError("Unknown finalization phase: " + str(phase))
    db_path = Path(config["db"])
    with closing(readonly(db_path)) as db:
        files = [dict(row) for row in db.execute("SELECT * FROM source_file")]
        if len(files) != 1 or (files[0]["status"], files[0]["record_count"], files[0]["gzip_verified"]) != ("complete", BASELINE["reviews"], 1):
            raise ValueError("Full source must be complete and CRC-verified before finalization")
        if Path(files[0]["path"]).resolve() != Path(config["source"]).resolve():
            raise ValueError("Configured source differs from the registered review source")
        counts = dict(products=db.execute("SELECT COUNT(*) FROM product").fetchone()[0],
                      users=db.execute("SELECT COUNT(*) FROM reviewer").fetchone()[0])
        count_read = db.execute("SELECT COUNT(*) FROM review").fetchone()[0]
        products = {row[0] for row in db.execute("SELECT product_id FROM product")} if phase == "integrate" else None
    census = validate_source_audit(config["source_audit"], files, counts, count_read)
    if not census["passed"]:
        raise ValueError("Independent source preflight failed: " + "; ".join(census["errors"]))
    result = dict(passed=True, source_audit=census)
    if phase == "integrate":
        metadata_source = Path(config["ucsd_source"])
        if not metadata_source.is_file():
            raise FileNotFoundError(metadata_source)
        evidence_input = [ROOT / path for path in config.get('supplemental_evidence', ['reports/real_evidence/normalized.real_evidence.jsonl'])]
        pilot_source = ROOT / "reports/pilot/crawl.sqlite"
        protected = {Path(config[name]).resolve() for name in ("source", "db", "source_audit", "ucsd_source")}
        protected.update(path.resolve() for path in evidence_input)
        protected.add(pilot_source.resolve())
        metadata_output = Path(config["metadata"]).resolve()
        filtered_output = metadata_output.parent / "real_evidence.in_inventory.jsonl"
        accepted, membership = prepare_real_evidence(evidence_input, products)
        protected.update(Path(row["snapshot_path"]).resolve() for row in accepted)
        if metadata_output in protected or filtered_output in protected or metadata_output == filtered_output:
            raise ValueError("Metadata outputs must not overwrite source, audit, database or evidence inputs")
        result.update(real_evidence=accepted, membership=membership)
        pilot = audit_source(pilot_source, expected_products=100)
        if not pilot["passed"]:
            raise ValueError("Pilot crawl evidence preflight failed: " + "; ".join(pilot["errors"]))
        if set(pilot["product_ids"]) - products:
            raise ValueError("Pilot crawl contains products absent from the raw review inventory")
        result["pilot_crawl"] = pilot
    return result


def saved_verification(config):
    """Resume SQL checks only while prior successful raw/entity reports are fresh."""
    reports, database = Path(config['reports']), Path(config['db']).resolve()
    values = {name: json.loads((reports / (name + '.json')).read_text(encoding='utf-8-sig'))
              for name in ('raw_roundtrip', 'quality', 'entity_audit')}
    raw, report, entity = (values[name] for name in ('raw_roundtrip', 'quality', 'entity_audit'))
    if not raw.get('passed') or not report.get('raw_review_release_ready') or not entity.get('passed'):
        raise ValueError('Successful raw, quality and entity reports are required')
    if Path(raw.get('db', '')).resolve() != database or Path(report.get('db', '')).resolve() != database:
        raise ValueError('Saved verification belongs to a different database')
    if report.get('scope') != 'production_full_corpus' or not report.get('checks') or not all(item.get('passed') is True for item in report['checks']):
        raise ValueError('Saved production quality checks are incomplete or failed')
    checks = {item['name'] for item in report['checks']}
    if not {'sqlite_integrity', 'foreign_keys', 'mapping_consistent', 'no_cross_product_dedup', 'no_orphan_canonical_review', 'independent_source_census'} <= checks:
        raise ValueError('Required full verification checks are missing')
    wal = Path(str(database) + '-wal')
    newest = database.stat().st_mtime
    if wal.exists() and wal.stat().st_size:
        raise ValueError('Uncheckpointed WAL prevents verification reuse')
    if datetime.fromisoformat(report['generated_at']).timestamp() < newest or any((reports / (name + '.json')).stat().st_mtime < newest for name in values):
        raise ValueError('Database changed after saved verification')
    audit_hash = hashlib.sha256(Path(config['source_audit']).read_bytes()).hexdigest()
    if audit_hash != report['independent_source_audit']['sha256'] or raw.get('source_sha256') != report['source_files'][0]['sha256']:
        raise ValueError('Source audit or source identity changed')
    return values


def run(config, phase, release_dir=None):
    if phase == "release" and not release_dir:
        raise ValueError("--release-dir is required for an immutable release")
    prepared = preflight(config, 'verify' if phase == 'verify-queries' else 'integrate' if phase == 'supplement' else phase)
    reports = Path(config["reports"])
    reports.mkdir(parents=True, exist_ok=True)
    db_path, audit_path = config["db"], Path(config["source_audit"])
    write_json(reports / (phase + "_preflight.json"), {key: value for key, value in prepared.items() if key != "real_evidence"})

    def stage(name, callback):
        started = time.monotonic()
        print(json.dumps(dict(stage=name, status="running", at=utc_now())), flush=True)
        result = callback()
        write_json(reports / (name + ".json"), result)
        print(json.dumps(dict(stage=name, status="complete", elapsed_s=round(time.monotonic()-started, 2))), flush=True)
        return result

    if phase == 'supplement':
        filtered = Path(config['metadata']).parent / 'real_evidence.in_inventory.jsonl'
        filtered.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in prepared['real_evidence']),encoding='utf8',newline='\n')
        write_json(reports/'real_evidence_membership.json',dict(prepared['membership'],output=str(filtered)))
        first = stage('real_integration',lambda: integrate(db_path,filtered,config['rule_version']))
        second = stage('real_integration_replay',lambda: integrate(db_path,filtered,config['rule_version']))
        if first['quarantined_count'] or any(second[key] for key in ('inserted_count','updated_count','quarantined_count','merged_count')):
            raise ValueError('Supplement integration or idempotence failed')
        previous = json.loads((reports/'idempotence.json').read_text(encoding='utf8')) if (reports/'idempotence.json').exists() else {}
        previous.update(supplemental_entities=second)
        previous['passed'] = bool(previous.get('passed'))
        write_json(reports/'idempotence.json',previous)
        return

    if phase == "integrate":
        init(db_path)
        replay = stage("ingest_replay", lambda: ingest(config["source"], db_path))
        if replay["status"] != "noop" or replay["inserted_count"] != 0:
            raise ValueError("Complete raw import did not replay as a no-op")
        with sqlite3.connect(db_path) as db:
            db.row_factory = sqlite3.Row
            source = dict(db.execute("SELECT * FROM source_file").fetchone())
        write_json(reports / "ingest.json", source)
        metadata = stage("metadata_import", lambda: import_ucsd(config["ucsd_source"], db_path, config["metadata"]))
        if metadata["invalid_count"]:
            raise ValueError("Unexpected invalid metadata rows; inspect raw quarantine")
        integration = stage("metadata_integration", lambda: integrate_batches(db_path, config["metadata"], config["rule_version"], batch_size=5000))
        if integration["quarantined_count"]:
            raise ValueError("Metadata integration quarantined rows; feed finalization blocked")
        stage("metadata_feed_sync", lambda: finalize_ucsd_feed(db_path, metadata["file_sha256"], config["rule_version"]))

        accepted = prepared["real_evidence"]
        filtered = Path(config["metadata"]).parent / "real_evidence.in_inventory.jsonl"
        filtered.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in accepted), encoding="utf-8", newline="\n")
        write_json(reports / "real_evidence_membership.json", dict(prepared["membership"], output=str(filtered)))
        first = stage("real_integration", lambda: integrate(db_path, filtered, config["rule_version"]))
        second = stage("real_integration_replay", lambda: integrate(db_path, filtered, config["rule_version"]))
        if first["quarantined_count"] or any(second[key] for key in ("inserted_count", "updated_count", "quarantined_count", "merged_count")):
            raise ValueError("Real evidence integration or idempotence failed")
        stage("pilot_crawl_import", lambda: import_pilot(ROOT / "reports/pilot/crawl.sqlite", Path(db_path),
              Path(config["data_root"]) / "pilot_snapshots", 100))
        replay_crawl = stage("pilot_crawl_import_replay", lambda: import_pilot(ROOT / "reports/pilot/crawl.sqlite", Path(db_path),
                           Path(config["data_root"]) / "pilot_snapshots", 100))
        if any(replay_crawl[key] for key in ("inserted_attempts", "inserted_product_pages", "updated_products")):
            raise ValueError("Crawl evidence replay changed production facts")
        stage("idempotence", lambda: dict(passed=True, raw_review=replay, real_entities=second, crawl_evidence=replay_crawl))
        return

    if phase in {"verify", "verify-queries"}:
        from verify_raw_roundtrip import verify
        saved = saved_verification(config) if phase == 'verify-queries' else None
        roundtrip = saved['raw_roundtrip'] if saved else stage("raw_roundtrip", lambda: verify(Path(db_path)))
        if not roundtrip["passed"]:
            raise ValueError("Raw source readback differs from the warehouse")
        report = saved['quality'] if saved else stage("quality", lambda: quality(db_path, full_integrity=True, source_audit=audit_path))
        if not report["raw_review_release_ready"]:
            raise ValueError("Full raw quality gate failed")
        entity = saved['entity_audit'] if saved else stage("entity_audit", lambda: audit_entities(db_path))
        if not entity["passed"]:
            raise ValueError("Entity field-lineage checks failed")
        stage("coverage", lambda: coverage(db_path))
        queries = stage("queries", lambda: run_queries(db_path))
        stage("export", lambda: export_products(db_path, reports))
        stage("verification", lambda: dict(passed=True, generated_at=utc_now(), raw_roundtrip=roundtrip["passed"],
              raw_quality=report["raw_review_release_ready"], entity_structure=entity["passed"], queries=queries["passed"],
              entity_human_approved=False, reused_saved_reports=bool(saved),
              report_sha256={name: hashlib.sha256((reports / (name + '.json')).read_bytes()).hexdigest() for name in ('raw_roundtrip', 'quality', 'entity_audit', 'queries')},
              scope="Raw review certification and structural acceptance; no entity accuracy certification."))
        return

    if not release_dir:
        raise ValueError("--release-dir is required for an immutable release")
    stage("release", lambda: release_reviews(db_path, Path(release_dir), source_audit=audit_path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("integrate", "supplement", "verify", "verify-queries", "release"))
    parser.add_argument("--config", type=Path, default=ROOT / "config/local.example.json")
    parser.add_argument("--release-dir", type=Path)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    run(config, args.phase, args.release_dir)
