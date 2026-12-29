"""Build a course release from the published product and review audit inventories."""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
from scripts.identify_pending_films import ODS, readonly, tsv_targets

BASE = PROJECT / "dw_project/data/course_v3/verified/dw_relational.sqlite"
AUDIT = PROJECT / "reports/course_requirements_audit"
RELEASE = PROJECT / "dw_project/data/course_v4/verified/dw_relational.sqlite"
VERSION = "course-v4-audited"
OTHER_CATEGORIES = {
    "series": "series", "collection": "collection", "music": "concert_other",
    "tv_special": "concert_other", "sport_event": "concert_other",
}


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def product_changes(audit):
    full = "full_pending_identification/all_pending_products.csv"
    swept = "movie_catalog_final_sweep/confirmed_movie_inventory.csv"
    residual = "residual_product_classification"
    changes = {}

    def add(row, relative, classification, subtype, imdb, rule, **evidence):
        asin = row["asin"]
        if asin in changes:
            raise ValueError(f"More than one published product decision for {asin}")
        movie_id = f"imdb:{imdb}" if imdb and classification == "movie" else None
        changes[asin] = (asin, classification, subtype, movie_id, rule, int(row["snap_review_rows"]),
                         json_text([relative]), json_text({"asin": asin, **evidence}))

    for row in csv_rows(audit / full):
        decision = row["decision"]
        if decision not in {"identified_series", "identified_other"}:
            continue
        category = "series" if decision == "identified_series" else "non_movie"
        if row["title_type"] == "纪录资料套装":
            category = "collection"
        elif row["title_type"] == "演出录像":
            category = "concert_other"
        add(row, full, category, row["title_type"] or category, None,
            row["evidence_rules"] or "initial_pending_product_audit",
            title=row["title"], work_reference=row["imdb_id"], review_records=row["snap_evidence_record_numbers"])
    for row in csv_rows(audit / swept):
        add(row, swept, "movie", "feature_film", row["imdb_id"], row["identification_batch"],
            title=row["title"], imdb_basics_line=row["imdb_row"])
    for name in ("new_movie_products.csv", "confirmed_non_movie_products.csv"):
        relative = f"{residual}/{name}"
        for row in csv_rows(audit / relative):
            subtype = row["category"]
            category = "movie" if subtype == "movie" else OTHER_CATEGORIES.get(subtype, "non_movie")
            add(row, relative, category, subtype, row["imdb_id"], row["rule"],
                title=row["title"], work_reference=row["imdb_id"],
                evidence_file=f"{residual}/evidence.jsonl", evidence_line=int(row["evidence_line"]))
    relative = f"{residual}/remaining_pending.csv"
    for row in csv_rows(audit / relative):
        add(row, relative, "uncertain", "uncertain", None, row["recheck_reason"], previous_reason=row["reason"])
    return changes.values()


def add_movies(db, raw):
    missing = {mid[5:].encode() for mid, in db.execute("""
        SELECT DISTINCT c.movie_id
        FROM new_product c LEFT JOIN dim_movie m USING(movie_id)
        WHERE c.movie_id IS NOT NULL AND m.movie_id IS NULL
    """)}
    source_movies = {}
    genres = []
    for _, row in tsv_targets(raw / "title.basics.tsv.gz",
                               "tconst titleType primaryTitle originalTitle isAdult startYear endYear runtimeMinutes genres",
                               missing):
        code, kind, primary, original, _, year, _, _, genre = [item.decode() for item in row]
        if kind != "movie":
            raise ValueError(f"Audited movie product points to IMDb {kind}: {code}")
        movie_id = f"imdb:{code}"
        year_value = int(year) if year.isdigit() else None
        source_movies[row[0]] = (movie_id, primary, original if original != "\\N" else primary,
                                 year_value, None, "year" if year_value else None, code, "verified", "movie")
        if genre != "\\N":
            genres.extend((movie_id, value) for value in genre.split(","))
    if source_movies.keys() != missing:
        raise ValueError(f"Missing IMDb source rows for {len(missing - source_movies.keys())} movie IDs")
    db.executemany("INSERT INTO dim_movie VALUES (?,?,?,?,?,?,?,?,?)", source_movies.values())
    db.executemany("INSERT OR IGNORE INTO dim_genre VALUES (?)", ((genre,) for _, genre in genres))
    db.executemany("INSERT INTO bridge_movie_genre VALUES (?,?)", genres)

    credits = {}
    for _, (mid, order, person, category, _, _) in tsv_targets(
        raw / "title.principals.tsv.gz", "tconst ordering nconst category job characters", missing
    ):
        if category in {b"actor", b"actress"}:
            credit = (mid, person, "cast")
            credits[credit] = min(int(order), credits.get(credit, int(order)))
    for _, (mid, directors, _) in tsv_targets(raw / "title.crew.tsv.gz", "tconst directors writers", missing):
        if directors != b"\\N":
            for person in directors.split(b","):
                credits[mid, person, "director"] = None

    wanted_people = {person for _, person, _ in credits}
    people = {
        row[0]: ("imdb:" + row[0].decode(), row[1].decode(), row[0].decode())
        for _, row in tsv_targets(raw / "name.basics.tsv.gz",
                                   "nconst primaryName birthYear deathYear primaryProfession knownForTitles", wanted_people)
        if row[1] != b"\\N"
    }
    db.executemany("INSERT OR IGNORE INTO dim_person VALUES (?,?,?)", people.values())
    db.executemany("INSERT INTO bridge_movie_person VALUES (?,?,?,?)", (
        (source_movies[mid][0], people[person][0], role, order)
        for (mid, person, role), order in credits.items() if person in people
    ))
    print(f"Added {len(source_movies):,} feature works and their available IMDb metadata", flush=True)
    return len(source_movies)


def sync_products(db, audit):
    db.execute("""
        CREATE TEMP TABLE new_product(
            product_id TEXT PRIMARY KEY, classification TEXT NOT NULL, subtype TEXT NOT NULL,
            movie_id TEXT, reason TEXT NOT NULL, snap_reviews INTEGER NOT NULL,
            sources_json TEXT NOT NULL, evidence_json TEXT NOT NULL)
    """)
    db.executemany("INSERT INTO new_product VALUES (?,?,?,?,?,?,?,?)", product_changes(audit))
    scope = db.execute("""
        SELECT (SELECT count(*) FROM new_product),
               (SELECT count(*) FROM catalog_review_coverage WHERE classification='uncertain'),
               (SELECT count(*) FROM new_product n LEFT JOIN catalog_review_coverage b USING(product_id)
                WHERE b.classification IS NOT 'uncertain' OR b.reviews IS NOT n.snap_reviews)
    """).fetchone()
    if scope[0] != scope[1] or scope[2]:
        raise ValueError(f"Audit, baseline waiting list, or raw review counts disagree: {scope}")

    db.execute("ALTER TABLE catalog_decision ADD COLUMN subtype TEXT")
    db.execute("UPDATE catalog_decision SET subtype=classification")
    db.execute("""
        UPDATE catalog_decision AS c SET
            old_classification='uncertain',classification=n.classification,subtype=n.subtype,
            movie_id=n.movie_id,reason=n.reason,sources_json=n.sources_json,evidence_json=n.evidence_json,rule_version=?
        FROM new_product n WHERE c.product_id=n.product_id
    """, (VERSION,))
    db.execute("""
        UPDATE dim_product AS p SET classification=n.classification FROM new_product n WHERE p.product_id=n.product_id
    """)
    db.execute("""
        UPDATE catalog_review_coverage AS c SET classification=n.classification,reason=n.reason
        FROM new_product n WHERE c.product_id=n.product_id
    """)
    print(f"Applied the published decisions for {scope[0]:,} previously uncertain ASINs", flush=True)


def sync_reviews(db, ods, audit, expected):
    attribution = audit / "film_review_attribution/review_attribution.sqlite"
    db.execute("ATTACH ? AS ods", (ods.resolve().as_uri() + "?mode=ro",))
    db.execute("ATTACH ? AS evidence", (attribution.resolve().as_uri() + "?mode=ro",))
    snap_file, = db.execute("SELECT file_id FROM ods.review WHERE record_number=1 LIMIT 1").fetchone()
    db.execute("""
        CREATE TABLE audit_review_attribution(
            review_id TEXT PRIMARY KEY, snap_record_number INTEGER UNIQUE NOT NULL, product_id TEXT NOT NULL,
            movie_id TEXT NOT NULL, reason TEXT NOT NULL, anchor_asin TEXT, anchor_snap_record_number INTEGER,
            edition_check TEXT NOT NULL)
    """)
    db.execute("""
        INSERT INTO audit_review_attribution
        SELECT r.source_review_id, a.snap_record_number, a.asin, n.movie_id, a.reason,
               a.anchor_asin, a.anchor_snap_record_number, a.edition_check
        FROM evidence.review_attribution a
        CROSS JOIN ods.review r ON r.file_id=? AND r.record_number=a.snap_record_number AND r.product_id=a.asin
        JOIN new_product n ON n.product_id=a.asin AND n.movie_id='imdb:'||a.imdb_id
        WHERE a.decision='feature_confirmed'
    """, (snap_file,))
    source, staged, matched = db.execute("""
        SELECT (SELECT count(*) FROM evidence.review_attribution WHERE decision='feature_confirmed'),
               (SELECT count(*) FROM audit_review_attribution),
               (SELECT count(*) FROM audit_review_attribution a JOIN fact_review f USING(review_id)
                WHERE f.movie_id IS NULL AND f.product_id=a.product_id)
    """).fetchone()
    if source != expected or staged != source or matched != expected:
        raise ValueError(f"Source, translated SNAP identities and unassigned fact rows disagree: {source, staged, matched}")
    db.execute("""
        UPDATE fact_review AS f
        SET movie_id=(SELECT a.movie_id FROM audit_review_attribution a WHERE a.review_id=f.review_id)
        WHERE f.review_id IN (SELECT review_id FROM audit_review_attribution)
    """)
    db.execute("""
        WITH counts AS (SELECT product_id,count(*) AS reviews FROM audit_review_attribution GROUP BY product_id)
        UPDATE catalog_review_coverage AS c SET film_reviews=c.film_reviews+counts.reviews
        FROM counts WHERE c.product_id=counts.product_id
    """)
    print(f"Linked {staged:,} review facts using exact SNAP record identities and feature evidence", flush=True)


def build(base, ods, audit, output):
    output = output.resolve()
    candidate = output.with_suffix(".building.sqlite")
    if output.exists() or candidate.exists():
        raise FileExistsError(f"Choose an unused snapshot destination: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    wanted = json.loads((audit / "residual_product_classification/summary.json").read_text(encoding="utf-8"))["after"]
    attribution = json.loads((audit / "film_review_attribution/summary.json").read_text(encoding="utf-8"))
    with closing(readonly(base)) as old, closing(sqlite3.connect(candidate.as_uri(), uri=True)) as db:
        old_film_reviews, = old.execute("SELECT sum(film_reviews) FROM catalog_review_coverage").fetchone()
        old.backup(db)
        db.execute("PRAGMA cache_size=-192000")
        db.execute("PRAGMA synchronous=NORMAL")
        with db:
            sync_products(db, audit)
            added_works = add_movies(db, ods.parent / "raw")
            db.execute("""
                INSERT INTO bridge_product_movie
                SELECT n.product_id,n.movie_id,'single_film_edition','confirmed'
                FROM new_product n JOIN dim_movie m USING(movie_id) WHERE m.title_type='movie'
            """)
            if db.execute("""
                SELECT count(*) FROM new_product n LEFT JOIN bridge_product_movie b
                  ON b.product_id=n.product_id AND b.movie_id=n.movie_id
                WHERE n.movie_id IS NOT NULL AND b.product_id IS NULL
            """).fetchone()[0]:
                raise ValueError("An accepted ASIN-to-feature mapping lacks a valid film dimension")
            added_reviews = attribution["review_decisions"]["feature_confirmed"]
            sync_reviews(db, ods, audit, added_reviews)
            db.execute("ANALYZE main")
        db.execute("DETACH ods")
        db.execute("DETACH evidence")
        classification = {c: {"products": p, "reviews": r, "film_reviews": f} for c, p, r, f in db.execute("""
            SELECT classification,count(*),sum(reviews),sum(film_reviews) FROM catalog_review_coverage GROUP BY 1
        """)}
        movies = classification["movie"]
        other = sum(v["products"] for k, v in classification.items() if k not in {"movie", "uncertain"})
        if (movies["products"], other, classification["uncertain"]["products"]) != (
            wanted["movie"], wanted["non_movie"], wanted["pending"]
        ):
            raise ValueError("Updated catalogue counts disagree with the published classification audit")
        raw_reviews, = db.execute("SELECT count(*) FROM fact_review").fetchone()
        mapped_reviews, = db.execute("SELECT count(*) FROM fact_review WHERE movie_id IS NOT NULL").fetchone()
        if raw_reviews != sum(v["reviews"] for v in classification.values()) or raw_reviews != 7911684:
            raise ValueError("The original SNAP review row count changed")
        if mapped_reviews != old_film_reviews + added_reviews or mapped_reviews != movies["film_reviews"]:
            raise ValueError("Confirmed review counts disagree across audit, facts and product coverage")
        if db.execute("PRAGMA main.quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite quick_check failed")
        report = {
            "snapshot": VERSION, "base": str(base), "all_products": sum(v["products"] for v in classification.values()),
            "all_reviews": raw_reviews, "feature_works": db.execute("SELECT count(*) FROM dim_movie").fetchone()[0],
            "baseline_film_reviews": old_film_reviews, "added_verified_film_reviews": added_reviews,
            "feature_review_facts": mapped_reviews, "added_imdb_works": added_works,
            "classification": classification, "decision_inventory": "residual_product_classification",
            "review_evidence": "film_review_attribution/review_attribution.sqlite",
        }
        with output.with_name("pending_priority.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("product_id", "snap_reviews", "decision_reason", "catalog_sources"))
            writer.writerows(db.execute("""
                SELECT r.product_id,r.reviews,d.reason,d.sources_json
                FROM catalog_review_coverage r JOIN catalog_decision d USING(product_id)
                WHERE r.classification='uncertain' ORDER BY r.reviews DESC,r.product_id LIMIT 1000
            """))
    candidate.replace(output)
    output.with_name("catalog_reconciliation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--ods", type=Path, default=ODS)
    parser.add_argument("--audit", type=Path, default=AUDIT)
    parser.add_argument("--output", type=Path, default=RELEASE)
    options = parser.parse_args()
    build(options.base, options.ods, options.audit, options.output)
