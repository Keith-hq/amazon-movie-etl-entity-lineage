"""Build a release-calendar snapshot from dated movie metadata matched by IMDb ID."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from dw_project.scripts.build_file_dw import AUDIT_TABLES, TABLES, export_table

ACTIVE = ROOT / "data/active_release.json"
DESTINATION = ROOT / "data/course_v5/verified"
SCOPE = "TMDB 作品资料登记的上映日，地区和发行方式未细分"
DAY_SCHEMA = "movie_release_evidence"
SOURCES = {
    "tmdb_bulk.zip": ("Full TMDB Movies Dataset", "https://www.kaggle.com/datasets/asaniczka/tmdb-movies-dataset-2023-930k-movies"),
    "tmdb_bulk_csv.zip": ("Full TMDB Movies Dataset", "https://www.kaggle.com/datasets/asaniczka/tmdb-movies-dataset-2023-930k-movies"),
    "tmdb_alternate.zip": ("TMDB Movies Daily Updates", "https://www.kaggle.com/datasets/alanvourch/tmdb-movies-daily-updates"),
    "tmdb_2017.zip": ("The Movies Dataset, v7", "https://www.kaggle.com/datasets/rounakbanik/the-movies-dataset"),
    "tmdb_netz.zip": ("The Movies Dataset, v7", "https://networks.skewed.de/net/movies_tmdb"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def dates_from_sources(imdb_year, archives):
    """Keep a single same-year day per IMDb ID and retain all supporting archive rows."""
    candidates = defaultdict(lambda: defaultdict(list))
    seen = defaultdict(set)
    source_reports = []
    csv.field_size_limit(16_000_000)
    for path in archives:
        name, url = SOURCES[path.name]
        counts = Counter()
        year_matches = set()
        with ZipFile(path) as archive:
            matched_member = None
            for member in archive.namelist():
                if not member.lower().endswith(".csv"):
                    continue
                with io.TextIOWrapper(archive.open(member), encoding="utf-8-sig", newline="") as stream:
                    rows = csv.DictReader(stream)
                    if not {"imdb_id", "release_date"}.issubset(rows.fieldnames or ()):
                        continue
                    matched_member = member
                    for row in rows:
                        imdb = (row.get("imdb_id") or "").strip()
                        if imdb not in imdb_year or (row.get("is_movie") or "").lower() in {"0", "false"}:
                            continue
                        counts["target_imdb_rows"] += 1
                        raw = (row.get("release_date") or "").strip()
                        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                            seen[imdb].add("missing_day")
                            counts["missing_day"] += 1
                            continue
                        try:
                            release = date.fromisoformat(raw)
                        except ValueError:
                            seen[imdb].add("invalid_day")
                            counts["invalid_day"] += 1
                            continue
                        if release.year != imdb_year[imdb][1]:
                            seen[imdb].add("year_disagrees")
                            counts["year_disagrees"] += 1
                            continue
                        if release.month == 1 and release.day == 1:
                            seen[imdb].add("possible_year_placeholder")
                            counts["possible_year_placeholder"] += 1
                            continue
                        status = (row.get("status") or "").strip().casefold()
                        if status and status != "released":
                            seen[imdb].add("unreleased_in_source")
                            counts["unreleased_in_source"] += 1
                            continue
                        tmdb = row.get("tmdb_id") or row.get("id") or ""
                        if not tmdb.isdecimal():
                            seen[imdb].add("invalid_source_id")
                            counts["invalid_source_id"] += 1
                            continue
                        evidence = {"archive": path.name, "member": member, "csv_line": rows.line_num, "tmdb_id": tmdb}
                        candidates[imdb][raw].append(evidence)
                        year_matches.add(imdb)
                    break
        if matched_member is None:
            raise ValueError(f"No CSV member with IMDb ID and release date: {path.name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        source_reports.append({"dataset": name, "url": url, "archive": path.name, "sha256": digest,
                               "matched_works_with_candidate_date": len(year_matches), "input_counts": dict(counts)})
        print(f"{path.name}: {len(year_matches):,} same-year IMDb matches with usable date candidates", flush=True)
    accepted = []
    unresolved = Counter()
    for imdb, (movie_id, _) in imdb_year.items():
        values = candidates.get(imdb, {})
        if len(values) == 1:
            day, evidence = next(iter(values.items()))
            accepted.append((movie_id, imdb, day, "tmdb_catalog_release_date", json.dumps(evidence, ensure_ascii=False)))
        elif len(values) > 1:
            unresolved["conflicting_usable_dates"] += 1
        else:
            unresolved[next((reason for reason in ("year_disagrees", "possible_year_placeholder", "invalid_day",
                                                   "invalid_source_id", "unreleased_in_source", "missing_day")
                             if reason in seen.get(imdb, ())), "no_matching_date_record")] += 1
    return accepted, source_reports, unresolved


def summarise(db, sources, unresolved):
    by_year = {
        str(year): {"total_movies": total, "dated_movies": dated}
        for year, total, dated in db.execute("""
            SELECT release_year,COUNT(*),COUNT(release_date)
            FROM dim_movie GROUP BY release_year ORDER BY release_year
        """)
    }
    n, dated = db.execute("SELECT count(*), count(release_date) FROM dim_movie").fetchone()
    if n != dated + sum(unresolved.values()) or not dated:
        raise ValueError("Release date coverage does not account for the complete movie dimension")
    return {"snapshot": "course-v5-release-calendar", "date_scope": SCOPE, "total_movies": n, "dated_movies": dated,
            "year_only_movies": n - dated, "coverage_percent": round(100 * dated / n, 2),
            "unresolved": dict(unresolved), "by_year": by_year, "source_archives": sources}


def augment_governance(stage, coverage, base_release):
    target = stage / "governance"
    shutil.copytree(ROOT / base_release["governance"], target)
    write_json(target / "release_date_coverage.json", coverage)
    provenance = read_json(target / "provenance.json")
    provenance["release_date_coverage"] = {
        key: value for key, value in coverage.items() if key != "by_year"
    }
    write_json(target / "provenance.json", provenance)
    catalog = read_json(target / "metadata_catalog.json")
    for item in catalog:
        if item["table"] == "dim_movie":
            item["description"] += f'，已补齐上映月日 {coverage["dated_movies"]:,} 部'
    catalog.append({"table": DAY_SCHEMA, "layer": "DWD", "grain": "one row per dated movie",
                    "rows": coverage["dated_movies"], "description": "具体上映日期、IMDb ID 与来源档案行定位"})
    write_json(target / "metadata_catalog.json", catalog)
    lineage = read_json(target / "lineage.json")
    lineage["nodes"].extend((
        {"id": "ext.tmdb_release_calendar", "type": "EXT", "desc": "TMDB 影片元数据归档的上映日期"},
        {"id": "dw.movie_release_evidence", "type": "DWD", "desc": "同 IMDb ID 和年份的日级上映日期证据"},
    ))
    lineage["edges"].extend((
        ["ext.tmdb_release_calendar", "dw.movie_release_evidence", "按 IMDb ID 与上映年份匹配"],
        ["dw.movie_release_evidence", "dw.dim_movie", "写入有效的日级上映日期"],
        ["dw.movie_release_evidence", "file.parquet", "导出可追溯的上映日期证据"],
    ))
    write_json(target / "lineage.json", lineage)


def build(base_release_file, output, archives):
    base = read_json(base_release_file)
    stage = output.with_name(output.name + ".building")
    if output.exists() or stage.exists():
        raise FileExistsError(f"Use a new release directory: {output}")
    stage.mkdir(parents=True)
    source_db = (ROOT / base["relational"]).resolve()
    db_path = (stage / "dw_relational.sqlite").resolve()
    base_readonly = source_db.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(base_readonly, uri=True)) as original, closing(sqlite3.connect(db_path)) as db:
        if original.execute("SELECT count(*) FROM dim_movie WHERE release_date IS NOT NULL").fetchone()[0]:
            raise ValueError("This build takes a year-only base release")
        imdb_year = {imdb: (movie, year) for imdb, movie, year in
                     original.execute("SELECT imdb_id,movie_id,release_year FROM dim_movie")}
        accepted, sources, unresolved = dates_from_sources(imdb_year, archives)
        original.backup(db)
        with db:
            db.execute("""
                CREATE TABLE movie_release_evidence(
                    movie_id TEXT PRIMARY KEY, imdb_id TEXT NOT NULL UNIQUE, release_date TEXT NOT NULL,
                    date_basis TEXT NOT NULL, sources_json TEXT NOT NULL,
                    FOREIGN KEY(movie_id) REFERENCES dim_movie(movie_id))
            """)
            db.executemany("INSERT INTO movie_release_evidence VALUES (?,?,?,?,?)", accepted)
            db.execute("""
                UPDATE dim_movie AS m SET release_date=e.release_date, release_precision='day'
                FROM movie_release_evidence e WHERE m.movie_id=e.movie_id
            """)
        coverage = summarise(db, sources, unresolved)
        if db.execute("""
            SELECT count(*) FROM movie_release_evidence e JOIN dim_movie m USING(movie_id)
            WHERE m.release_date IS NOT e.release_date OR m.imdb_id IS NOT e.imdb_id
               OR CAST(substr(e.release_date,1,4) AS INTEGER) <> m.release_year OR m.release_precision <> 'day'
        """).fetchone()[0]:
            raise ValueError("Written release dates disagree with their evidence")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite quick_check failed")
        print(f"SQLite retained {coverage['dated_movies']:,} exact days across {coverage['total_movies']:,} works", flush=True)

        original_files = (ROOT / base["parquet"]).resolve()
        warehouse = stage / "parquet/warehouse"
        shutil.copytree(original_files, warehouse)
        file_report = read_json(source_db.with_name("file_build.json"))
        schema = read_json(original_files.parent / "schema.json")
        file_report["reused_snapshot"] = base["snapshot"]
        file_report["reexported_tables"] = ["dim_movie", DAY_SCHEMA]
        for name, fields in (("dim_movie", TABLES["dim_movie"]), (DAY_SCHEMA, AUDIT_TABLES[DAY_SCHEMA])):
            started = time.perf_counter()
            file_report["tables"][name] = export_table(db, name, fields, warehouse)
            file_report["seconds"][name] = round(time.perf_counter() - started, 2)
            schema["tables"][name] = {field.name: str(field.type) for field in fields}
        file_report["bytes"] = sum(path.stat().st_size for path in warehouse.rglob("*.parquet"))
        file_report["files"] = sum(1 for _ in warehouse.rglob("*.parquet"))
        write_json(stage / "file_build.json", file_report)
        write_json(warehouse.parent / "schema.json", schema)

    for name in ("catalog_reconciliation.json", "pending_priority.csv"):
        shutil.copy2(source_db.with_name(name), stage / name)
    write_json(stage / "release_date_coverage.json", coverage)
    augment_governance(stage, coverage, base)
    stage.rename(output)
    print(json.dumps({k: coverage[k] for k in ("dated_movies", "year_only_movies", "coverage_percent", "unresolved")},
                     ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-release", type=Path, default=ACTIVE)
    parser.add_argument("--output", type=Path, default=DESTINATION)
    parser.add_argument("--source", type=Path, action="append", required=True)
    args = parser.parse_args()
    for source in args.source:
        if source.name not in SOURCES or not source.is_file():
            parser.error(f"Unsupported or missing source archive: {source}")
    try:
        build(args.base_release, args.output.resolve(), args.source)
    except BadZipFile as error:
        parser.exit(1, f"{error}\n")
