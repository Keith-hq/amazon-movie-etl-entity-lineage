"""Read-only production review against the original assignment, not the plan.

This records observed state and missing evidence; it never grants a release.
"""
import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amazon_etl.entities import evaluate_pairs


def read_report(relative):
    path = ROOT / relative
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None


def handoff_status():
    """Check that a previously hashed handoff still names unchanged local files."""
    manifest = read_report('reports/production/data_handoff.json') or {}
    if manifest.get('passed') is not True:
        return False
    try:
        for key in ('database', 'source', 'source_audit', 'quality', 'verification'):
            item = manifest[key]
            path = Path(item['path'])
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (item['bytes'], item['mtime_ns']):
                return False
        wal = Path(manifest['database']['path'] + '-wal')
        return not wal.exists() or wal.stat().st_size == 0
    except (OSError, KeyError, TypeError):
        return False


POPULATIONS = ROOT / "evaluation/populations"


def read_population(kind):
    """Count the complete candidate population for one entity type.

    Reads the exhaustive enumeration written by
    scripts/build_exhaustive_populations.py / scripts/enumerate_person_name_variants.py
    and the annotation staging written on top of it. Nothing here re-samples.
    """
    if kind == "movie":
        path = POPULATIONS / "movie_cross_version_population.jsonl"
        labelled_path = POPULATIONS / "movie_labelled.jsonl"
        definition = ("every pair of ASINs whose UCSD product description explicitly links the "
                      "same imdb.com/title/ttNNNNNNN; full-file scan of all 203,766 records")
    else:
        path = POPULATIONS / "person_population.jsonl"
        labelled_path = POPULATIONS / "person_labelled.jsonl"
        definition = ("every pair of different nconst whose primaryName folds to the same token "
                      "sequence (case/diacritic/whitespace folding); full scan of all 15,759,432 "
                      "name.basics rows")
    # The person file exceeds 5 GiB. Hash/count it in bounded memory; never
    # retain tens of millions of pair IDs or read_bytes() the complete file.
    summary_name = "movie_population_summary.json" if kind == "movie" else "person_population_summary.json"
    summary = read_report("evaluation/populations/" + summary_name) or {}
    digest, rows, tail = hashlib.sha256(), 0, b""
    if path.is_file():
        with path.open("rb") as stream:
            while block := stream.read(4 * 1024 * 1024):
                digest.update(block)
                rows += block.count(b"\n")
                tail = block[-1:]
        rows += int(bool(tail) and tail != b"\n")
    sha = digest.hexdigest() if path.is_file() else None
    bound = bool(sha and summary.get("sha256") == sha)
    return {
        "rows": rows, "file": str(path.relative_to(ROOT)) if path.is_file() else None,
        "sha256": sha, "definition": definition, "summary_hash_matches": bound,
        "reported_unique_pairs": summary.get("unique_pairs", rows) if bound else None,
        "reported_duplicate_pairs": summary.get("duplicate_pairs") if bound else None,
        "unique_count_scope": "Bound to enumerator summary; this review verifies bytes and row count, not pair uniqueness",
        "coverage": "Candidate enumeration does not constitute an independent labelled evaluation sample.",
    }


def review_labels(kind):
    path = ROOT / "evaluation" / (kind + "_pairs.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()] if path.exists() else []
    eligible = [row for row in rows if row.get("annotation_origin") == "human"
                and row.get("evaluation_role") != "development_example"
                and row.get("annotation_method") == "manual_evidence_review"
                and row.get("human_review_confirmed") is True and isinstance(row.get("label"), bool)]
    metric, reason = None, "Requires explicit manual evidence review, at least 100 distinct pairs and both classes."
    try:
        if path.is_file():
            metric = evaluate_pairs(path, kind)
            reason = None
    except (ValueError, TypeError, KeyError) as exc:
        reason = str(exc)
    return {
        "file": str(path.relative_to(ROOT)), "pairs": len(rows),
        "unique_ids": len({row.get("pair_id") for row in rows}),
        "claimed_human_labels": sum(row.get("annotation_origin") == "human" and isinstance(row.get("label"), bool) for row in rows),
        "human_labelled": len(eligible),
        "pending_human": sum(row.get('evaluation_role') != 'development_example' for row in rows) - len(eligible),
        "excluded_development_examples": sum(row.get('evaluation_role') == 'development_example' for row in rows),
        "positive_labels": sum(row["label"] for row in eligible),
        "negative_labels": sum(not row["label"] for row in eligible),
        "strata": dict(Counter(row.get("sampling_stratum", "unknown") for row in rows)),
        "metrics": metric, "acceptance_blocker": reason,
        "scope": "Self-declared manual review cannot automatically prove independence or factual identity.",
    }


def verification_summary(result):
    production = result["production"]
    count = lambda table: production["count_" + table][0]["n"]
    quality_report = read_report("reports/production/quality.json") or {}
    release_report = read_report("reports/production/release.json") or {}
    verification_report = read_report("reports/production/verification.json") or {}
    queues = result.get("candidate_queues", {})
    human_ready = all(queues.get(kind, {}).get("metrics") for kind in ("movie", "person"))
    return {
        "official_counts_match": {"reviews": count("review") == 7911684, "products": count("product") == 253059, "users": count("reviewer") == 889176},
        "source_record_accounting": sum(row["record_count"] for row in production["source_files"]) == count("review") + count("quarantine"),
        "mapping_count_matches_raw": count("review") == count("review_mapping"),
        "exact_duplicate_record_count": count("review") - count("logical_review"),
        "sqlite_integrity_passed": production.get("integrity") == [{"integrity_check": "ok"}],
        "foreign_key_violation_count": len(production.get("foreign_keys", [])),
        "full_foreign_key_check_completed": "foreign_keys" in production,
        "raw_release_certified": bool(quality_report.get("raw_review_release_ready") and release_report.get("database")),
        "large_data_handoff_current": handoff_status(),
        "entity_accuracy_certified": bool(human_ready and verification_report.get("entity_human_approved")),
        "scope_note": "This review verifies census, complete SQLite integrity and foreign keys. Immutable releases require copied-database verification; the assignment also permits large-file handoff using verified locations, checksums and recovery instructions. Entity accuracy requires independent human evaluation.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/local.example.json")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/review/assignment_review.json")
    parser.add_argument("--reuse-verified-quality", action="store_true", help="Reuse fresh completed production verification; do not repeat full scans")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    source_doc = ROOT / "数据存储与管理_ETL作业说明.docx"
    result = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "assignment": str(source_doc), "assignment_sha256": hashlib.sha256(source_doc.read_bytes()).hexdigest(),
        "scope": "Original assignment compliance review; read-only production census, integrity and foreign keys. Not a complete raw release certification.",
        "overall_accepted": False, "production": {}, "timings_seconds": {},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    def query(name, sql):
        started = time.monotonic()
        print(json.dumps({"check": name, "status": "running"}), flush=True)
        value = [dict(row) for row in db.execute(sql)]
        result["production"][name] = value
        result["timings_seconds"][name] = round(time.monotonic() - started, 2)
        save()
        print(json.dumps({"check": name, "status": "completed", "elapsed": result["timings_seconds"][name]}), flush=True)
        return value

    db_path = Path(config["db"]).resolve()
    db = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    # Integrity checks traverse large text-key indexes. The SQLite default 2 MiB
    # cache causes excessive random reads on this 20 GiB warehouse.
    db.execute("PRAGMA cache_size=-524288")
    db.execute("BEGIN")
    try:
        result["production"]["database"] = str(db_path)
        query("source_files", "SELECT * FROM source_file")
        for table in ("review", "product", "reviewer", "logical_review", "review_mapping", "quarantine", "quality_issue", "metadata_product", "metadata_feed_member", "source_record", "source_integration", "movie", "person", "product_movie", "movie_person", "field_assertion", "field_selection"):
            query("count_" + table, f'SELECT COUNT(*) AS n FROM "{table}"')
        query("crawl_states", "SELECT crawl_status,COUNT(*) AS n FROM product GROUP BY crawl_status")
        query("classifications", "SELECT classification,COUNT(*) AS n FROM product GROUP BY classification")
        query("entity_runs", "SELECT run_id,input_path,started_at,finished_at,status,inserted_count,updated_count,quarantined_count,merged_count FROM entity_run ORDER BY started_at")
        query("metadata_files", "SELECT file_sha256,status,read_count,matched_count,unmatched_count,invalid_count,gzip_verified FROM metadata_file")
        query("quality_issue_types", "SELECT field_name,issue_code,COUNT(*) AS n FROM quality_issue GROUP BY field_name,issue_code")
        query("uncollected_without_reason", "SELECT COUNT(*) AS n FROM product WHERE crawl_status='not_collected' AND (crawl_reason IS NULL OR trim(crawl_reason)='')")
        if args.reuse_verified_quality:
            quality = read_report("reports/production/quality.json") or {}
            verification = read_report("reports/production/verification.json") or {}
            wal = Path(str(db_path) + "-wal")
            # A read-only connection can create an empty WAL in a writable
            # directory. Its creation time is not a change to database facts.
            newest_write = max(p.stat().st_mtime for p in (db_path, wal)
                               if p.exists() and (p == db_path or p.stat().st_size))
            generated = datetime.fromisoformat(quality.get("generated_at", "1970-01-01T00:00:00+00:00")).timestamp()
            if not verification.get("passed") or not quality.get("raw_review_release_ready") or Path(quality.get("db", "")).resolve() != db_path or generated < newest_write:
                raise ValueError("Production quality/verification reports are missing, stale, failed or bound to another database")
            checks = {row["name"]: row for row in quality["checks"]}
            if not all(checks.get(name, {}).get("passed") for name in ("sqlite_integrity", "foreign_keys")):
                raise ValueError("Recorded SQLite checks failed")
            result["production"]["integrity"] = [{"integrity_check": "ok"}]
            result["production"]["foreign_keys"] = []
            result["check_provenance"] = {"method": "Fresh production full verification report reused", "quality_generated_at": quality["generated_at"], "quality_sha256": hashlib.sha256((ROOT / "reports/production/quality.json").read_bytes()).hexdigest()}
        else:
            query("integrity", "PRAGMA integrity_check")
            query("foreign_keys", "PRAGMA foreign_key_check")
    finally:
        db.close()
    result["candidate_queues"] = {}
    for kind in ("movie", "person"):
        # The metric queue must be the COMPLETE population, not a sample: every
        # candidate the definition admits is counted, and the count is read back
        # from the written file so it cannot drift from the data.
        population = read_population(kind)
        queue_path = ROOT / f"reports/real_evidence/{kind}_evaluation_queue.jsonl"
        queue_rows = [json.loads(line) for line in queue_path.read_text(encoding="utf-8").splitlines()
                      if line.strip()] if queue_path.exists() else []
        result["candidate_queues"][kind] = {
            **review_labels(kind),
            "population_audit": population,
            "population_file": population["file"],
            "population_sha256": population["sha256"],
            "population_definition": population["definition"],
            "sample_only_queues": {
                "file": str(queue_path.relative_to(ROOT)) if queue_path.exists() else None,
                "pairs": len(queue_rows),
                "note": "Original convenience sample. Assignment requires at least 100 independently reviewed pairs per type; exhaustive enumeration is supplementary.",
            },
            "hard_case_coverage": population["coverage"],
        }
    examples = read_report("reports/real_evidence/agent_verified_examples.json")
    catalogue = read_report("reports/catalog_evidence/agent_verified_examples.json") or {}
    version_pairs = examples.get('movie_cross_version_same_work', []) + catalogue.get('movie_cross_version_same_work', [])
    version_ids = {tuple(sorted((pair['left']['product_id'], pair['right']['product_id']))) for pair in version_pairs}
    aliases = examples.get('person_alias_merge_pairs', [])
    excluded_products = set((read_report('reports/production/real_evidence_membership.json') or {}).get('excluded_products', []))
    inventory_aliases = [row for row in aliases if row['product_id'] not in excluded_products]
    result["examples"] = {
        "cross_version_movie_pairs": len(version_ids),
        "cross_version_distinct_works": len({pair['left']['imdb_id'] for pair in version_pairs}),
        "movie_nonmerge_pairs": len(examples["movie_same_title_do_not_merge"]),
        "person_cross_source_pairs": len(examples["person_cross_source_same_identity"]),
        "actual_name_variant_pairs_in_cross_source_examples": len({(row['source_name'], row['canonical_name'], row['external_id']) for row in aliases if row['source_name'] != row['canonical_name']}),
        "actual_name_variant_pairs_in_review_inventory": len({(row['source_name'], row['canonical_name'], row['external_id']) for row in inventory_aliases if row['source_name'] != row['canonical_name']}),
        "supplemental_only_alias_examples": len(aliases) - len(inventory_aliases),
        "example_sources": ["reports/real_evidence/agent_verified_examples.json", "reports/catalog_evidence/agent_verified_examples.json"],
        "verification_origin": "agent_verified_not_independent_human_evaluation",
        "person_nonmerge_candidate_pairs": len(examples["person_same_name_distinct_records"]),
        "warning": "Different IMDb IDs establish different source records, not independently proven different real people. Upstream duplicates require human checking.",
    }
    result["field_coverage"] = read_report("reports/production/coverage.json")
    expected_reports = ("quality", "metadata_integration", "metadata_feed_sync", "real_integration", "entity_audit", "idempotence", "queries", "verification", "release")
    result["production_report_presence"] = {name: (ROOT / f"reports/production/{name}.json").is_file() for name in expected_reports}
    quality_report = read_report("reports/production/quality.json") or {}
    metadata_report = read_report("reports/production/metadata_integration.json") or {}
    feed_report = read_report("reports/production/metadata_feed_sync.json") or {}
    real_report = read_report("reports/production/real_integration.json") or {}
    entity_report = read_report("reports/production/entity_audit.json") or {}
    idempotence_report = read_report("reports/production/idempotence.json") or {}
    query_report = read_report("reports/production/queries.json") or {}
    verification_report = read_report("reports/production/verification.json") or {}
    release_report = read_report("reports/production/release.json") or {}
    data_delivered = bool(release_report.get('database') or handoff_status())
    raw_ready = bool(quality_report.get("raw_review_release_ready"))
    entity_structural_ready = bool(entity_report.get("passed") or quality_report.get("entity", {}).get("passed"))
    human_ready = all(result["candidate_queues"].get(kind, {}).get("metrics") for kind in ("movie", "person"))
    production_counts = {key: result["production"].get("count_" + key, [{"n": 0}])[0]["n"] for key in ("movie", "person", "metadata_product", "metadata_feed_member")}
    result["requirements"] = [
        {"section": "四 任务1", "status": "complete" if raw_ready else "pending", "finding": "全量数量、源审计和完整性质量门槛通过；不可变副本状态另见交付项。" if raw_ready else "全量源数据已导入，但原始评论质量报告尚未通过。"},
        {"section": "四 任务2/3", "status": "complete_inventory_partial_acquisition" if metadata_report.get("status") == "completed" and feed_report.get("status") == "completed" else "partial", "finding": f"元数据产品 {production_counts['metadata_product']} 条、feed 成员 {production_counts['metadata_feed_member']} 条；整合报告和产品采集状态已按批次写入。"},
        {"section": "六 任务4", "status": "complete_structural_pending_human" if production_counts["movie"] else "incomplete", "finding": f"生产库已形成 {production_counts['movie']} 个电影实体，保守匹配、版本历史和非合并规则保留证据；准确率仍需独立人工评价。" if production_counts["movie"] else "电影实体规则已实现，但生产实体尚未形成。"},
        {"section": "六 任务5", "status": "complete_structural_pending_human" if production_counts["person"] else "incomplete", "finding": f"生产库已形成 {production_counts['person']} 个人物实体并保留跨来源证据；别名、上游重复和非合并准确率仍需独立人工评价。" if production_counts["person"] else "人物实体规则已实现，但生产实体尚未形成。"},
        {"section": "七 任务6/7/8", "status": "complete" if raw_ready and entity_structural_ready else "implemented_pending_production_verification", "finding": "年份/发售日期语义、缺失、冲突和八字段精确去重已通过生产质量与实体结构检查。" if raw_ready and entity_structural_ready else "规则和隔离测试已完成，生产质量或实体结构检查尚未通过。"},
        {"section": "八 ETL", "status": "python_production_verified_pdi_isolated_only" if idempotence_report.get("passed") else "partial", "finding": "PDI定义、隔离运行和生产整合幂等报告均已留存。" if idempotence_report.get("passed") else "PDI定义和隔离运行证据存在，生产贯通报告尚未齐全。"},
        {"section": "九 血缘", "status": "complete_structural_pending_human" if entity_structural_ready else "isolated_acceptance_only", "finding": "生产字段断言、选择、影响查询和审计检查已形成；实体准确性仍受人工标注门槛约束。" if entity_structural_ready else "真实隔离实体库的字段证据已验证，生产实体审计尚未通过。"},
        {"section": "十 人工评价", "status": "complete" if human_ready else "pending_human", "finding": "电影和人物各至少100对已由人工标注并可计算指标。" if human_ready else f"电影已标注 {result['candidate_queues'].get('movie', {}).get('human_labelled', 0)} 对，人物已标注 {result['candidate_queues'].get('person', {}).get('human_labelled', 0)} 对；程序不代填标签。"},
        {"section": "十 可复现/结果查询", "status": "complete" if query_report.get("passed") and idempotence_report.get("passed") else "partial", "finding": "生产7条查询、重跑幂等和验证报告均已通过。" if query_report.get("passed") and idempotence_report.get("passed") else "合成样本和隔离查询已有证据，生产查询或幂等报告尚未齐全。"},
        {"section": "十一 交付", "status": "data_reference_delivered_entity_pending" if data_delivered and not human_ready else ("complete" if data_delivered else "not_final"), "finding": "数据已按发布副本或作业允许的大文件位置、校验值和恢复方法交接；电影/人物准确率仍等待人工评价。" if data_delivered else "尚无当前有效的数据交接清单。"},
    ]
    result["completed_at"] = datetime.now(timezone.utc).isoformat()
    examples_ready = all(result["examples"].get(key, 0) >= 5 for key in ("cross_version_movie_pairs", "movie_nonmerge_pairs", "actual_name_variant_pairs_in_cross_source_examples", "person_nonmerge_candidate_pairs"))
    result["example_requirements_met"] = examples_ready
    result["overall_accepted"] = bool(raw_ready and data_delivered and entity_structural_ready and human_ready and examples_ready and query_report.get("passed") and idempotence_report.get("passed") and verification_report.get("passed") and verification_report.get("entity_human_approved"))
    result["verification_summary"] = verification_summary(result)
    save()
    print(json.dumps({"report": str(args.output), "overall_accepted": result["overall_accepted"]}), flush=True)


if __name__ == "__main__":
    main()
