"""Build the assignment delivery package from verified project artifacts.

The package intentionally omits the multi-gigabyte source and warehouse files.
Their locations, sizes, hashes, and recovery commands are retained in the
production data handoff report and in EXCLUDED_LARGE_DATA.md.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DATE = "20261108"
DELIVERY_ROOT = ROOT / "delivery"
PACKAGE_NAME = f"数据存储与管理_ETL_课程提交包_{PACKAGE_DATE}"
STAGING = DELIVERY_ROOT / PACKAGE_NAME
ZIP_PATH = DELIVERY_ROOT / f"{PACKAGE_NAME}.zip"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_file(source: Path, target_relative: str, records: list[dict]) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    target = STAGING / target_relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    records.append({
        "path": target_relative.replace("\\", "/"),
        "bytes": target.stat().st_size,
        "sha256": sha256(target),
    })


def copy_tree(
    source_root: Path,
    target_root: str,
    records: list[dict],
    suffixes: set[str] | None = None,
    skip_suffixes: set[str] | None = None,
) -> None:
    if not source_root.is_dir():
        raise FileNotFoundError(source_root)
    skip_suffixes = skip_suffixes or set()
    for source in sorted(source_root.rglob("*")):
        if not source.is_file():
            continue
        if any(part in {"__pycache__", ".pytest_cache", ".parts"} for part in source.parts):
            continue
        if source.suffix.lower() in skip_suffixes:
            continue
        if suffixes is not None and source.suffix.lower() not in suffixes:
            continue
        relative = source.relative_to(source_root).as_posix()
        copy_file(source, f"{target_root}/{relative}", records)


def write_text(relative: str, text: str, records: list[dict]) -> None:
    target = STAGING / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    records.append({
        "path": relative,
        "bytes": target.stat().st_size,
        "sha256": sha256(target),
    })


def main() -> None:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    STAGING.mkdir(parents=True)
    DELIVERY_ROOT.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []

    root_files = {
        "README.md": "演示与复现说明/README.md",
        "assignment_extracted.txt": "演示与复现说明/assignment_extracted.txt",
        "pyproject.toml": "完整实现/pyproject.toml",
        "requirements.lock.txt": "完整实现/requirements.lock.txt",
    }
    for source_relative, target_relative in root_files.items():
        copy_file(ROOT / source_relative, target_relative, records)

    for directory in ("amazon_etl", "pdi", "sql", "config", "scripts", "tests"):
        copy_tree(ROOT / directory, f"完整实现/{directory}", records)
    copy_tree(ROOT / "data" / "fixtures", "数据与证据/data/fixtures", records)
    copy_file(ROOT / "data" / "evaluation" / "annotation_template.jsonl", "数据与证据/data/evaluation/annotation_template.jsonl", records)

    copy_file(ROOT / "docs" / "Amazon电影评论ETL项目报告.docx", "项目报告/Amazon电影评论ETL项目报告.docx", records)
    copy_tree(ROOT / "docs" / "assets", "项目报告/assets", records)

    copy_file(ROOT / "evaluation" / "PDI验收说明.md", "演示与复现说明/PDI验收说明.md", records)
    copy_file(ROOT / "evaluation" / "README.md", "演示与复现说明/evaluation-README.md", records)
    copy_tree(ROOT / "evaluation" / "hard_cases", "数据与证据/evaluation/hard_cases", records)
    copy_tree(ROOT / "evaluation" / "final_holdout", "数据与证据/evaluation/final_holdout", records, skip_suffixes={".png"})
    for relative in (
        "evaluation/movie_pairs.jsonl",
        "evaluation/person_pairs.jsonl",
        "evaluation/movie_pairs.full.jsonl",
        "evaluation/person_pairs.full.jsonl",
    ):
        copy_file(ROOT / relative, f"数据与证据/{relative}", records)
    for relative in (
        "evaluation/populations/movie_population_summary.json",
        "evaluation/populations/person_population_summary.json",
        "evaluation/populations/movie_annotation_summary.json",
    ):
        copy_file(ROOT / relative, f"数据与证据/{relative}", records)

    closure = ROOT / "reports" / "closure_20261107"
    for relative in (
        "assignment_checklist.json",
        "production_runtime.json",
        "pdi_smoke.json",
    ):
        copy_file(closure / relative, f"数据与证据/reports/closure_20261107/{relative}", records)
    copy_tree(closure / "production", "数据与证据/reports/closure_20261107/production", records, skip_suffixes={".lock"})
    copy_tree(closure / "evaluation", "数据与证据/reports/closure_20261107/evaluation", records, skip_suffixes={".png"})
    copy_tree(ROOT / "reports" / "catalog_evidence", "数据与证据/reports/catalog_evidence", records, suffixes={".json", ".jsonl"})
    copy_tree(ROOT / "reports" / "real_evidence", "数据与证据/reports/real_evidence", records, suffixes={".json", ".jsonl"})
    copy_tree(ROOT / "reports" / "real_source_snapshots", "数据与证据/reports/real_source_snapshots", records)

    delivery_readme = """# ETL assignment delivery package

Package date: 2026-11-08

The archive is organized into four folders matching the assignment materials:
`项目报告`, `完整实现`, `数据与证据`, and `演示与复现说明`.

It contains the required project report Word document, runnable source and PDI
definitions, SQL model and queries, dependency/configuration templates, tests,
full inventory disposition evidence, lineage/matching evidence, evaluation
sets, fixed offline fixtures, and current production verification reports.

The current inventory contains 253,059 products. The acquisition run requested
3 bounded live probes, then opened the domain circuit after unusable responses:
252,947 products remain `not_collected` and were not HTTP attempts; 11 are
`blocked`, 11 are `not_found`, and 90 are `parse_failed`. This is disclosed in
the report and the per-product manifest. The package does not represent the
deferred rows as successful pages or as individually inaccessible pages.

The 7,911,684-review warehouse and original source archives are too large for
this archive. Their exact paths, byte lengths, SHA-256 values, and recovery
commands are in `数据与证据/reports/closure_20261107/production/data_handoff.json`
and `演示与复现说明/EXCLUDED_LARGE_DATA.md`. The included offline demo database is the runnable
small acceptance fixture; use a new database path when recovering production.

Start with `演示与复现说明/README.md`, then read
`项目报告/Amazon电影评论ETL项目报告.docx` and
`数据与证据/reports/closure_20261107/assignment_checklist.json`. Verify every
extracted file against `演示与复现说明/DELIVERY_MANIFEST.json` before use.
"""
    write_text("演示与复现说明/DELIVERY_README.md", delivery_readme, records)

    excluded = """# Excluded large data and recovery references

The assignment permits large data to be delivered by checksum, storage
location, and recovery instructions. The following are intentionally not
duplicated in this archive:

| Item | Location and evidence |
|---|---|
| Production warehouse (about 26 GB) | `数据与证据/reports/closure_20261107/production/data_handoff.json`, field `database` |
| Full Amazon review source | `数据与证据/reports/closure_20261107/production/data_handoff.json`, field `source` |
| UCSD metadata and IMDb source archives | `数据与证据/reports/closure_20261107/production/data_handoff.json`, field `metadata_and_supplemental_sources` |
| Generated full person population | `evaluation/populations/person_population.jsonl` in the working directory; the included `数据与证据/evaluation/populations/person_population_summary.json` records its scope |

The production handoff records SHA-256, byte length, modification identity,
and PowerShell/Python recovery commands. Do not use a recovered database in
place of the original without rerunning the source audit, quality checks,
lineage checks, and PDI verification.
"""
    write_text("演示与复现说明/EXCLUDED_LARGE_DATA.md", excluded, records)

    records.sort(key=lambda item: item["path"])
    manifest = {
        "package_name": PACKAGE_NAME,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(ROOT),
        "deferred_product_count": 252947,
        "all_product_pages_requested": False,
        "file_count": len(records),
        "files": records,
    }
    manifest_path = STAGING / "演示与复现说明" / "DELIVERY_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    manifest_hash = sha256(manifest_path)
    (STAGING / "演示与复现说明" / "DELIVERY_MANIFEST.sha256").write_text(f"{manifest_hash}  DELIVERY_MANIFEST.json\n", encoding="ascii", newline="\n")

    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for source in sorted(STAGING.rglob("*")):
            if source.is_file():
                archive.write(source, source.relative_to(DELIVERY_ROOT).as_posix())
    print(json.dumps({
        "staging": str(STAGING),
        "zip": str(ZIP_PATH),
        "file_count": len(records) + 2,
        "staging_bytes": sum(path.stat().st_size for path in STAGING.rglob("*") if path.is_file()),
        "zip_bytes": ZIP_PATH.stat().st_size,
        "manifest_sha256": manifest_hash,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
