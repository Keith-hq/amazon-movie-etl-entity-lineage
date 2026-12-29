"""Resolve remaining uncertain ASINs with explicit, source-backed rules.

Input is the residual pending inventory produced by the final sweep
(`reports/course_requirements_audit/movie_catalog_final_sweep/remaining_pending.csv`).
Each ASIN is re-examined against every local catalogue source (Kaggle, UCSD,
SNAP 2006/2014, UCSD 2018, page snapshots), the verified release credits and the
full IMDb movie title/credit tables.

Rules are ordered from strongest to weakest and each requires a positive,
locatable piece of evidence.  Anything weaker stays `uncertain` with a reason.

Outputs (under `reports/course_requirements_audit/residual_evidence_resolution/`):
  decisions.csv     one row per input ASIN: class, work, rule, evidence locators
  evidence.jsonl    full per-ASIN evidence payload (catalogue records, credits)
  summary.json      rule/class counts and conservation checks
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import json
from pathlib import Path
import pickle
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dw_project.scripts.reconcile_catalog import readonly

DEFAULT_INPUT = ROOT / "reports/course_requirements_audit/movie_catalog_final_sweep/remaining_pending.csv"
DEFAULT_RELEASE = ROOT / "dw_project/data/course_v3/verified/dw_relational.sqlite"
DEFAULT_ODS = Path("D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite")
DEFAULT_OUTPUT = ROOT / "reports/course_requirements_audit/residual_evidence_resolution"
DEFAULT_IMDB_CACHE = Path("D:/datasets/dw_tmp")

VERSION = "residual-evidence-v1.2.0"

# Strong series wording only: explicit season / series numbering or episodes.
SEASON_SERIES = re.compile(
    r"\b(?:complete|entire|final)\s+(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"\d+(?:st|nd|rd|th))?\s*(?:season|series)\b|"
    r"\b(?:season|series)\s*(?:[:#-]\s*)?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b|"
    r"\b\d+(?:st|nd|rd|th)\s+season\b|\bepisode\s+\d+\b",
    re.I,
)
COLLECTION_TITLE = re.compile(
    r"\b(?:double feature|triple feature|quadruple feature|trilogy|quadrilogy|"
    r"movie collection|film collection|collection set|complete collection|"
    r"\d+\s*[- ]?(?:movie|film)s?\s*(?:collection|pack|set|box)|\d+\s*(?:movie|film)\s*pack|"
    r"(?:two|three|four|five|six|seven|eight|nine|ten)\s*[- ]?(?:movie|film)s?\b|"
    r"marathon|film favorites)\b",
    re.I,
)
CONCERT_TITLE = re.compile(
    r"\b(?:live in concert|in concert|concert film|concert collection|live at [a-z][\w' ]{2,}|"
    r"live from [a-z][\w' ]{2,}|one night only|world tour|music video collection|"
    r"greatest hits)\b",
    re.I,
)
NONFILM_TITLE = re.compile(
    r"\b(?:workout|fitness|aerobics?|yoga|pilates|instructional|tutorial|training video|"
    r"training course|exercise video)\b",
    re.I,
)
NONFILM_CATEGORY = {
    "exercise & fitness", "exercise videos", "instructional", "software", "video games",
    "blank media", "exercise",
}
CONCERT_CATEGORY = {"music videos & concerts", "music video & concerts"}
# Titles that pack several works together.  These must never be treated as a
# single-film edition by the movie rule.
MULTI_WORK_PACK = re.compile(
    r"/|\b\d+\s*&\s*\d+\b|\b(?:one|two|three|four|five)\s*&\s*(?:one|two|three|four|five)\b|"
    r"\b\d+\s+and\s+\d+\b|\s&\s",
    re.I,
)
# Edition / packaging wording that may follow a film title in a retail title.
EDITION_REST = re.compile(
    r"(?:(?:the\s+)?(?:dvd|vhs|blu ray|bluray|umd|laserdisc|hd dvd|dvd r|pal|ntsc|"
    r"region \d|special edition|collector s edition|collectors edition|deluxe edition|"
    r"limited edition|anniversary edition|widescreen|fullscreen|full screen|colorized|"
    r"remastered|restored|international version|uncut|unrated|director s cut|"
    r"extended edition|amazon com exclusive|bollywood|classic|midnight|silent|"
    r"roger corman s cult classics|signature selection|ultimate edition|"
    r"ultimate collector s edition|enhanced|keepcase|slim case|snap case|clamshell|"
    r"repackaged|exclusive color version|archival dvd recordable|"
    r"(?:two|three|four|2|3|4)\s*(?:disc|tape|dvd)\s*(?:edition|set|special edition)?|"
    r"(?:19|20)\d\d)(?:\s+|$)){0,6}",
    re.I,
)
FILM_CONTEXT = (
    " this movie ", " the movie ", " this film ", " the film ", " the story ",
    " the plot ", " in the film ", " the ending ", " the scene ", " stars ", " directed by ",
    " the characters ", " film adaptation ", " feature film ", " the acting ",
)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def parse_categories(source, value):
    if not value:
        return []
    if isinstance(value, list):
        return [p for p in value if isinstance(p, list)]
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    if source == "ucsd_2018" and isinstance(parsed, dict):
        parsed = parsed.get("category", [])
    if isinstance(parsed, list) and parsed and all(isinstance(x, str) for x in parsed):
        return [parsed]
    return [p for p in parsed if isinstance(p, list)]


def load_catalogue(ods, scope):
    records = defaultdict(list)
    queries = (
        ("kaggle", "SELECT product_id,title,category FROM sup_kaggle_product"),
        ("ucsd_all", "SELECT product_id,title,categories_json FROM sup_ucsd_all_product"),
        ("snap_2014", "SELECT product_id,title,categories_json FROM sup_snap_2014_product"),
        ("snap_2006", "SELECT product_id,title,product_group FROM sup_snap_2006_product"),
        ("ucsd_2018", "SELECT product_id,title,classification_evidence FROM metadata_product"),
        ("page", "SELECT product_id,title,classification FROM sup_page_product"),
        ("reader", "SELECT product_id,title,classification FROM sup_reader_product"),
    )
    for source, query in queries:
        for asin, title, categories in ods.execute(query):
            if asin in scope and title:
                records[asin].append({"source": source, "title": title,
                                      "categories": parse_categories(source, categories)})
    for asin, raw in ods.execute("SELECT parent_asin,raw_json FROM sup_parent_record"):
        if asin not in scope:
            continue
        try:
            item = json.loads(raw)
        except (TypeError, ValueError):
            continue
        title = item.get("title")
        if not title:
            continue
        records[asin].append({"source": "parent", "title": title,
                              "categories": parse_categories("parent", item.get("categories"))})
    return records


def load_credits(release):
    people = dict(release.execute("SELECT person_id,canonical_name FROM dim_person"))
    credits = defaultdict(lambda: {"director": set(), "cast": set()})
    for movie, person, role in release.execute(
        "SELECT movie_id,person_id,role FROM bridge_movie_person WHERE role IN ('director','cast')"
    ):
        name = people.get(person)
        if name:
            credits[movie][role].add(name.casefold())
    return credits


def split_names(value):
    if not value:
        return []
    return [x.strip().casefold() for x in re.split(r"[,;]", str(value))
            if len(x.strip()) > 2]


def norm_title(value):
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def strip_edition(title):
    title = re.sub(r"\s*[\[(][^\[\]()]{0,80}[\])]\s*$", "", title).strip()
    title = re.sub(r"\s+(?:vhs|dvd|blu-?ray|tape|umd|laserdisc|hd dvd|ntsc|pal)\s*$", "",
                   title, flags=re.I).strip()
    return title


def title_matches_movie(parent_title, movie_title):
    """Parent title equals the movie title or starts with it, allowing only
    edition/packaging wording afterwards."""
    if not parent_title or not movie_title:
        return False
    parent, movie = norm_title(parent_title), norm_title(movie_title)
    if not parent or not movie:
        return False
    if parent == movie:
        return True
    if parent.startswith(movie + " "):
        rest = parent[len(movie) + 1:]
        return bool(EDITION_REST.fullmatch(rest.strip()))
    return False


def film_context(text):
    low = " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()) + " "
    return any(marker.strip() in low for marker in FILM_CONTEXT)


def decide(asin, records, credits, by_director, parent_details, movie_titles,
           imdb_index, imdb_dir, imdb_cast, reviews_text):
    """Return (classification, movie_id, rule, evidence)."""
    # 1. Explicit non-feature category, from any catalogue source.
    for record in records:
        for path in record["categories"]:
            leaf = path[-1].casefold() if path else ""
            if leaf in NONFILM_CATEGORY:
                return "non_movie", "", "explicit_non_film_category", {
                    "source": record["source"], "title": record["title"], "category": path}
            if leaf in CONCERT_CATEGORY:
                return "concert_other", "", "explicit_concert_category", {
                    "source": record["source"], "title": record["title"], "category": path}
    # 2. Explicit television category with no Movies path and explicit TV wording.
    for record in records:
        paths = record["categories"]
        if not paths:
            continue
        heads = {p[1].casefold() for p in paths if len(p) >= 2}
        if "tv" in heads and "movies" not in heads and SEASON_SERIES.search(record["title"]):
            return "series", "", "tv_category_with_series_title", {
                "source": record["source"], "title": record["title"], "category": paths[0]}
    # 3. Explicit season/series wording wins over collection wording.
    for record in records:
        if SEASON_SERIES.search(record["title"]):
            return "series", "", "explicit_series_title", {
                "source": record["source"], "title": record["title"]}
    # 4. Explicit multi-work wording in an exact title.
    for record in records:
        title = record["title"]
        if COLLECTION_TITLE.search(title):
            return "collection", "", "explicit_multi_work_title", {
                "source": record["source"], "title": title}
        if CONCERT_TITLE.search(title):
            return "concert_other", "", "explicit_concert_title", {
                "source": record["source"], "title": title}
        if NONFILM_TITLE.search(title):
            return "non_movie", "", "explicit_non_film_title", {
                "source": record["source"], "title": title}
    # 5. Verified release credits: one film whose credited cast overlaps the
    # product's listed actors in at least two names, the director matches, and
    # the parent title agrees with the candidate movie title.
    if parent_details:
        directors = split_names(parent_details.get("directors"))
        actors = set(split_names(parent_details.get("actors")))
        title = parent_details.get("title") or ""
        if directors and actors and not COLLECTION_TITLE.search(title) and not MULTI_WORK_PACK.search(title):
            candidates = set()
            for name in directors:
                candidates |= by_director.get(name, set())
            hits = [(mid, len(credits[mid]["cast"] & actors)) for mid in candidates]
            hits = [hit for hit in hits if hit[1] >= 2]
            if len(hits) == 1:
                mid, overlap = hits[0]
                if title_matches_movie(title, movie_titles.get(mid, "")):
                    return "movie", mid, "structured_parent_director_cast_and_title", {
                        "parent_title": title, "directors": directors,
                        "cast_overlap": overlap, "movie_id": mid,
                        "movie_title": movie_titles.get(mid)}
    # 6. IMDb full movie index: exact title (after stripping edition wording)
    # must resolve to one movie, corroborated by parent credits and/or film
    # context in the product's own reviews.
    if imdb_index:
        clean_titles = []
        for record in records:
            title = record["title"]
            if COLLECTION_TITLE.search(title) or MULTI_WORK_PACK.search(title):
                continue
            clean_titles.append((record["source"], title))
        if parent_details and parent_details.get("title"):
            title = parent_details["title"]
            if not COLLECTION_TITLE.search(title) and not MULTI_WORK_PACK.search(title):
                clean_titles.append(("parent", title))
        seen = set()
        for source, title in clean_titles:
            key = norm_title(strip_edition(title)) or norm_title(title)
            if not key or key in seen:
                continue
            seen.add(key)
            cands = imdb_index.get(key)
            if not cands:
                continue
            year_match = re.search(r"[\[(]((?:18|19|20)\d\d)[\])]", title)
            if year_match:
                narrowed = [c for c in cands if c[1] == year_match.group(1)]
                if narrowed:
                    cands = narrowed
            if len(cands) != 1:
                continue
            mid, year, primary = cands[0]
            if not year.isdigit() or int(year) > 2012:
                continue
            directors = split_names((parent_details or {}).get("directors"))
            actors = set(split_names((parent_details or {}).get("actors")))
            credit_hit = bool(
                (directors and (imdb_dir.get(mid, set()) & set(directors)))
                or (actors and len(imdb_cast.get(mid, set()) & actors) >= 2)
            )
            reviews = reviews_text.get(asin, "")
            title_mention = bool(reviews and norm_title(primary) and norm_title(primary) in norm_title(reviews))
            review_film = title_mention and film_context(reviews)
            year_in_review = bool(year and reviews and re.search(r"\b" + re.escape(year) + r"\b", reviews))
            title_has_year = bool(year_match and year_match.group(1) == year)
            # Require corroboration beyond a bare title mention: credited
            # director/cast, or a film-context review that also states the
            # work's release year (or the title itself carries that year).
            corroborated = credit_hit or (review_film and (year_in_review or title_has_year))
            if not corroborated:
                continue
            if credit_hit and review_film:
                rule = "imdb_exact_title_credit_and_review_context"
            elif credit_hit:
                rule = "imdb_exact_title_and_parent_credits"
            elif title_has_year:
                rule = "imdb_exact_title_with_year_and_review_context"
            else:
                rule = "imdb_exact_title_review_context_and_year"
            return "movie", f"imdb:{mid}", rule, {
                "source": source, "title": title, "imdb_id": mid,
                "imdb_title": primary, "imdb_year": year,
                "credit_hit": credit_hit, "review_film_context": review_film,
                "year_in_review": year_in_review, "title_has_year": title_has_year}
    return "uncertain", "", "insufficient_evidence", {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--release", type=Path, default=DEFAULT_RELEASE)
    parser.add_argument("--ods", type=Path, default=DEFAULT_ODS)
    parser.add_argument("--imdb-cache", type=Path, default=DEFAULT_IMDB_CACHE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    pending = {row["asin"]: row for row in read_csv(args.input)}
    with closing(readonly(args.ods)) as ods:
        records = load_catalogue(ods, set(pending))
        parent_details = {}
        for asin, raw in ods.execute("SELECT parent_asin,raw_json FROM sup_parent_record"):
            if asin not in pending:
                continue
            try:
                item = json.loads(raw)
            except (TypeError, ValueError):
                continue
            details = item.get("details") or {}
            parent_details[asin] = {
                "title": item.get("title"),
                "directors": details.get("Director") or details.get("Directors"),
                "actors": details.get("Actors") or details.get("Actor"),
            }
        reviews_text = {}
        asins = list(pending)
        for start in range(0, len(asins), 500):
            batch = asins[start:start + 500]
            for asin, summary, body in ods.execute(
                "SELECT product_id,summary,review_text FROM review WHERE product_id IN (%s)"
                % ",".join("?" for _ in batch), tuple(batch)
            ):
                text = (summary or "") + " " + (body or "")
                current = reviews_text.get(asin)
                if current is None:
                    reviews_text[asin] = text[:6000]
                elif len(current) < 6000:
                    reviews_text[asin] = (current + " " + text)[:6000]
    with closing(readonly(args.release)) as release:
        credits = load_credits(release)
        movie_titles = dict(release.execute("SELECT movie_id,title FROM dim_movie"))
    by_director = defaultdict(set)
    for mid, roles in credits.items():
        for name in roles["director"]:
            by_director[name].add(mid)

    imdb_index, imdb_dir, imdb_cast = {}, {}, {}
    index_path = args.imdb_cache / "imdb_movie_titles.pickle"
    credit_path = args.imdb_cache / "imdb_movie_credit_names.pickle"
    if index_path.is_file() and credit_path.is_file():
        imdb_index = pickle.loads(index_path.read_bytes())
        imdb_dir, imdb_cast = pickle.loads(credit_path.read_bytes())
    print(f"imdb index titles={len(imdb_index)} directors={len(imdb_dir)} cast={len(imdb_cast)}", flush=True)

    counts = Counter()
    rule_counts = Counter()
    with (args.output / "decisions.csv").open("w", encoding="utf-8-sig", newline="") as stream, (
        args.output / "evidence.jsonl"
    ).open("w", encoding="utf-8") as evidence_stream:
        writer = csv.writer(stream)
        writer.writerow(("asin", "classification", "movie_id", "rule", "snap_review_rows",
                         "prior_reason", "evidence_json"))
        for asin in sorted(pending):
            row = pending[asin]
            classification, mid, rule, evidence = decide(
                asin, records.get(asin, []), credits, by_director,
                parent_details.get(asin), movie_titles, imdb_index, imdb_dir, imdb_cast,
                reviews_text)
            counts[classification] += 1
            rule_counts[rule] += 1
            writer.writerow((asin, classification, mid, rule, row["snap_review_rows"],
                             row["reason"], json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))))
            evidence_stream.write(json.dumps({
                "asin": asin, "classification": classification, "movie_id": mid, "rule": rule,
                "prior_reason": row["reason"], "catalogue_records": records.get(asin, []),
                "parent_details": parent_details.get(asin), "evidence": evidence,
            }, ensure_ascii=False, separators=(",", ":")) + "\n")

    total = len(pending)
    summary = {
        "version": VERSION,
        "input": str(args.input),
        "input_pending": total,
        "classification": dict(counts),
        "rules": dict(rule_counts),
        "conservation": {
            "input": total,
            "output": sum(counts.values()),
            "balanced": total == sum(counts.values()),
        },
        "source_release": str(args.release),
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
