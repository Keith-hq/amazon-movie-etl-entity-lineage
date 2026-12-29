"""Identify works among pending SNAP ASINs without publishing review assignments."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import html
import json
from pathlib import Path
import pickle
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sample_pending_catalog import ODS, RELEASE, readonly

VERSION = "pending-films-v1.1"
MOVIE = "movie"
SERIES = {"tvSeries", "tvMiniSeries", "tvEpisode"}
HISTORICAL_END = 2012
PUNCTUATION = re.compile(r"[^\w]+", re.UNICODE)
CARRIER = re.compile(
    r"\s+(?:\[([^\[\]]+)\]|\(([^()]+)\)|[-–]\s*((?:dvd|blu[ -]?ray|vhs|umd)\b[^\n]*))\s*$",
    re.I,
)
MEDIA = re.compile(
    r"\b(?:dvd|blu[ -]?ray|vhs|laserdisc|umd|widescreen|fullscreen|full screen|edition|"
    r"remaster(?:ed)?|unrated|region\s*\d|uk import|pal|ntsc|criterion|vcd|digital copy)\b",
    re.I,
)
PACK = re.compile(
    r"\b(?:box(?:ed)? set|double feature|triple feature|[2-9]\s*[- ]?movie (?:pack|collection)|"
    r"complete (?:season|series|collection)|(?:season|series|volume|vol\.)\s*\d+|"
    r"trilogy|anthology|movie collection|collection of \d|(?:\d+\s*)film collection)\b",
    re.I,
)
CATALOG_NONFILM = re.compile(
    r"\b(?:television series|tv series|television movie|tv movie|complete season|concert footage|"
    r"fitness instructor|instructional video|karaoke|computer software|video game)\b",
    re.I,
)
YEAR_SUFFIX = re.compile(r"\s*[\[(]((?:18|19|20)\d\d)[\])]\s*$")
IMDB_LINK = re.compile(r"imdb\.com/title/(tt\d{5,12})\b", re.I)
HTML_TAG = re.compile(r"<[^<>]{1,800}>")
QUOTED = re.compile(r"""(?:"([^"\r\n]{2,100})"|“([^”\r\n]{2,100})”|(?:<i>|<em>)([^<]{2,100})(?:</i>|</em>))""", re.I)
REVIEW_PREFIXES = (
    "the movie ", "the film ", "dvd of ", "movie called ", "film called ",
    "i bought ", "i watched ", "i rented ", "i saw ", "review of ",
)
CLAUSE = re.compile(r"""\s+(?:is|was|has|follows|stars|opens|tells|features|directed|starring)\b""", re.I)
PACK_REVIEW = re.compile(
    r"\b(?:this|the)\s+(?:\w+\s+){0,2}(?:box(?:ed)? set|\d[ -]movie pack|four[ -]pack|double feature|"
    r"triple feature|movie collection|complete season|complete series)\b",
    re.I,
)
RELEASE_CLUE = re.compile(r"\b(?:18|19|20)\d\d\b")
TITLE_WORDS = re.compile(r"\w+(?:['’]\w+)?", re.UNICODE)
PREFIX = re.compile(r"^\s*(?:the (?:film|movie)\s+)?[\"'“‘\(\[]*", re.I)
CATALOG_PLACEHOLDERS = {
    "a movie", "a film", "the movie", "the film", "this movie", "this film", "dvd", "video",
    "great", "excellent", "good", "love", "wow", "classic", "great movie", "great film",
    "a classic", "good movie", "the best", "best movie", "worst movie", "film review",
}
COMMON_TEXT = CATALOG_PLACEHOLDERS | {
    "a", "an", "and", "first", "he", "i", "it", "my", "never", "no", "not", "on", "one",
    "so", "she", "that", "the", "they", "this", "us", "we", "when", "who", "why", "you",
    "fun", "funny", "okay", "nice", "amazing", "great", "awesome", "review", "fantastic",
    "the dvd", "the film", "the movie", "movie", "film", "bad", "bad movie",
}
REVIEW_COLUMNS = (
    "product_id,record_number,reviewer_id,review_time,score,summary,review_text"
)


def key(value):
    return PUNCTUATION.sub(" ", html.unescape(value or "").casefold()).strip()


def title_key(title):
    title = html.unescape(title or "").strip()
    while suffix := CARRIER.search(title):
        note = next(part for part in suffix.groups() if part is not None)
        if not MEDIA.search(note) or PACK.search(note):
            break
        title = title[:suffix.start()].rstrip()
    title = re.sub(r"\s+(?:dvd|vhs|blu[ -]?ray|laserdisc|umd)$", "", title, flags=re.I)
    year = YEAR_SUFFIX.search(title)
    return (key(title[:year.start()]), int(year[1])) if year else (key(title), None)


def review_fingerprint(user, when, score, short, body):
    payload = json.dumps([user, when, score, short, body], ensure_ascii=False, separators=(",", ":"))
    return hashlib.blake2b(payload.encode(), digest_size=16).digest()


def source_year(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).year if timestamp is not None else None


def say(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def inventory(release):
    with closing(readonly(release)) as conn:
        pending = {
            row[0]: (int(row[1]), bool(json.loads(row[2])), row[3])
            for row in conn.execute(
                """SELECT d.product_id,r.reviews,d.sources_json,d.reason
                   FROM catalog_decision d JOIN catalog_review_coverage r USING(product_id)
                   WHERE d.classification='uncertain'"""
            )
        }
        anchors = dict(conn.execute(
            """SELECT d.product_id,m.imdb_id
               FROM catalog_decision d JOIN dim_movie m USING(movie_id)
               WHERE d.classification='movie' AND m.title_type='movie' AND m.imdb_id IS NOT NULL"""
        ))
    return pending, anchors


def read_reviews(conn, limits=None):
    conn.execute("PRAGMA cache_size=-24000")
    query = f"SELECT {REVIEW_COLUMNS} FROM review NOT INDEXED"
    if limits is None:
        return conn.execute(query)
    return conn.execute(query + " WHERE rowid BETWEEN ? AND ?", limits)


def dump(path, data):
    scratch = path.with_suffix(".part")
    with scratch.open("wb") as stream:
        pickle.dump(data, stream, protocol=5)
    scratch.replace(path)


def load(path):
    with path.open("rb") as stream:
        return pickle.load(stream)


def stage_anchors(args):
    pending, anchors = inventory(args.release)
    seen, earliest, counts = {}, {}, Counter()
    with closing(readonly(args.ods)) as conn:
        for i, (asin, rid, user, when, score, short, body) in enumerate(read_reviews(conn), 1):
            if asin in pending:
                counts[asin] += 1
                if when is not None and (asin not in earliest or when < earliest[asin]):
                    earliest[asin] = when
            mid = anchors.get(asin)
            if mid and user and when is not None and len(body.strip()) >= 80:
                digest = review_fingerprint(user, when, score, short, body)
                if digest not in seen:
                    seen[digest] = (mid, asin, rid)
                elif seen[digest] and seen[digest][0] != mid:
                    seen[digest] = None
            if i % 1_000_000 == 0:
                say(stage="anchors", scanned=i, fingerprints=len(seen))
    if counts != {asin: meta[0] for asin, meta in pending.items()}:
        raise ValueError("SNAP and the release have different pending review inventories")
    dump(args.work / "anchors.pickle", (seen, earliest, dict(counts)))
    say(stage="anchors complete", fingerprints=len(seen), products=len(counts), reviews=sum(counts.values()))


def detail_names(values, *, split, reverse=False):
    if not isinstance(values, list):
        values = [values]
    names = set()
    for value in values:
        if not isinstance(value, str):
            continue
        if split:
            parts = re.split(r"[,;|]", value)
        else:
            parts = [value]
        names.update(normal for part in parts if len((normal := key(part)).split()) >= 2)
        # Older Amazon exports sometimes have a single ordered last, first credit.
        if reverse and value.count(",") == 1 and len(key(value).split()) in (2, 3):
            last, first = value.split(",")
            names.add(key(first + " " + last))
    return names


def structured(raw):
    details = raw.get("details") or raw.get("evidence", {}).get("details") or {}
    if not isinstance(details, dict):
        details = {}
    fields = {key(k): v for k, v in details.items()}
    actors, directors = set(), set()
    for field in ("actors", "starring"):
        actors.update(detail_names(fields.get(field), split=True, reverse=True))
        actors.update(detail_names(
            [r.get("name") for r in raw.get(field, []) if isinstance(r, dict)]
            if isinstance(raw.get(field), list) else [], split=False,
        ))
    actors.update(detail_names(
        [r.get("name") for r in raw.get("cast", []) if isinstance(r, dict)]
        if isinstance(raw.get("cast"), list) else [], split=False,
    ))
    for field in ("director", "directors"):
        directors.update(detail_names(fields.get(field), split=True, reverse=True))
    directors.update(detail_names(
        [r.get("name") for r in raw.get("directors", []) if isinstance(r, dict)]
        if isinstance(raw.get("directors"), list) else [], split=False,
    ))
    categories = raw.get("categories") or raw.get("category") or []
    return actors, directors, categories


def catalog_record(catalog, asin, source, locator, title, raw=None, brand=None):
    if not isinstance(title, str) or not title.strip():
        return
    normalized, year = title_key(title)
    if not normalized or normalized in CATALOG_PLACEHOLDERS:
        return
    actors, directors, categories = structured(raw or {})
    brands = detail_names(brand, split=False)
    record = (source, str(locator), title[:500], normalized, year,
              tuple(sorted(actors)), tuple(sorted(directors)), tuple(sorted(brands)),
              bool(PACK.search(title) or CATALOG_NONFILM.search(title)
                   or re.search(r"music videos?\s*&\s*concerts|movies & tv.{0,12}tv shows",
                                str(categories), re.I)))
    catalog[asin].append(record)


def read_catalog(ods, pending):
    catalog = defaultdict(list)
    with closing(readonly(ods)) as db:
        for source, query in (
            ("kaggle", "SELECT product_id,product_id,title,NULL FROM sup_kaggle_product"),
            ("snap_2006", "SELECT product_id,source_record_id,title,NULL FROM sup_snap_2006_product"),
            ("snap_2014", "SELECT product_id,line_number,title,NULL FROM sup_snap_2014_product"),
            ("ucsd_all", "SELECT product_id,product_id,title,brand FROM sup_ucsd_all_product"),
        ):
            for asin, locator, title, brand in db.execute(query):
                if asin in pending:
                    catalog_record(catalog, asin, source, locator, title, brand=brand)
        for source, query in (
            ("ucsd_2018_normalized", "SELECT product_id,source_id,title,normalized_json FROM metadata_product"),
            ("amazon_page", "SELECT product_id,final_url,title,parsed_json FROM sup_page_product"),
            ("amazon_reader", "SELECT product_id,target_url,title,parsed_json FROM sup_reader_product"),
            ("ucsd_2018_historical", "SELECT product_id,line_number,NULL,raw_json FROM sup_historical_record"),
            ("ucsd_2023_parent_exact",
             """SELECT i.product_id,s.line_number,NULL,s.raw_json FROM sup_inventory_candidate i
                JOIN sup_parent_record s USING(source_id) WHERE i.product_id=s.parent_asin"""),
        ):
            for asin, locator, title, text in db.execute(query):
                if asin not in pending or not text:
                    continue
                raw = json.loads(text)
                catalog_record(catalog, asin, source, locator, title or raw.get("title"), raw, raw.get("brand"))
        # An explicitly different parent ASIN is useful for candidate generation only.
        for asin, parent, line, text in db.execute(
            """SELECT product_id,parent_asin,metadata_line,parent_metadata_json
               FROM sup_review_parent_lineage WHERE parent_asin<>product_id"""):
            if asin in pending and text:
                raw = json.loads(text)
                catalog_record(catalog, asin, "ucsd_2023_parent_indirect", f"{parent}:{line}", raw.get("title"))
    return dict(catalog)


def tsv(path, header):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        if f.readline().rstrip("\r\n").split("\t") != header.split():
            raise ValueError(f"Unexpected TSV header: {path}")
        for number, line in enumerate(f, 2):
            yield number, line.rstrip("\r\n").split("\t")


def read_works(raw, catalog_keys):
    works, keys = {}, defaultdict(list)
    for line, (mid, kind, primary, original, adult, year, _, _, genres) in tsv(
        raw / "title.basics.tsv.gz",
        "tconst titleType primaryTitle originalTitle isAdult startYear endYear runtimeMinutes genres",
    ):
        yr = int(year) if year.isdigit() else None
        if yr and yr > HISTORICAL_END:
            continue
        if kind == "tvEpisode" and key(primary) not in catalog_keys and key(original) not in catalog_keys:
            continue
        if kind in {"tvEpisode", "short", "videoGame", "tvShort"} and not yr and key(primary) not in catalog_keys:
            continue
        works[mid] = (kind, yr, primary, original, line, genres)
        for normalized in {key(primary), key(original)} - {""}:
            keys[normalized].append(mid)
    say(stage="IMDb basics", historical_works=len(works), title_keys=len(keys))
    return works, keys


def add_aliases(path, works, keys, catalog_keys):
    aliases = {}
    if not path or not path.is_file():
        return aliases
    for line, (mid, _, title, region, language, _, _, _) in tsv(
        path, "titleId ordering title region language types attributes isOriginalTitle"
    ):
        if mid not in works:
            continue
        normalized = key(title)
        if not normalized or (normalized not in catalog_keys and region not in {"US", "GB", "XWW"} and language != "en"):
            continue
        ids = keys[normalized]
        if mid not in ids:
            ids.append(mid)
            aliases[normalized, mid] = line
    say(stage="IMDb localized title aliases", added=len(aliases), title_keys=len(keys))
    return aliases


def stage_index(args):
    pending, _ = inventory(args.release)
    catalog = read_catalog(args.ods, pending)
    all_keys = {r[3] for records in catalog.values() for r in records}
    say(stage="local catalog", products=len(catalog), title_keys=len(all_keys))
    works, keys = read_works(args.raw, all_keys)
    aliases = add_aliases(args.akas, works, keys, all_keys)
    dump(args.work / "title_index.pickle", (catalog, works, dict(keys), aliases))
    sources = {}
    for name in ("movies.txt.gz", "title.basics.tsv.gz"):
        manifest = args.raw / name.replace(".tsv.gz", ".manifest.json").replace(".txt.gz", ".txt.gz.manifest.json")
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            sources[name] = {key_: data[key_] for key_ in ("url", "sha256", "bytes") if key_ in data}
    if args.akas and args.akas.is_file():
        with args.akas.open("rb") as f:
            sources["title.akas.tsv.gz"] = {
                "url": "https://datasets.imdbws.com/title.akas.tsv.gz",
                "sha256": hashlib.file_digest(f, "sha256").hexdigest(),
                "bytes": args.akas.stat().st_size,
            }
    (args.work / "source_provenance.json").write_text(json.dumps(sources, indent=2) + "\n", encoding="utf-8")


def year_ok(work_year, first_year):
    return work_year is None or first_year is None or work_year <= first_year


def possible_ids(keys, works, normalized, year, before):
    return tuple(mid for mid in keys.get(normalized, ())
                 if year_ok(works[mid][1], before) and (year is None or works[mid][1] == year))


def match_prefix(value, index, *, strong):
    value = PREFIX.sub("", value, count=1)
    words = TITLE_WORDS.finditer(value[:125])
    winner = None
    terms = []
    for i, token in enumerate(words, 1):
        if i > 10:
            break
        terms.append(token[0].replace("'", " ").replace("’", " ").casefold())
        normalized = " ".join(terms)
        if normalized not in index or normalized in COMMON_TEXT:
            continue
        tail = value[token.end():]
        qualified = bool(CLAUSE.match(tail) or tail[:1] in {":", ".", "!", ",", '"', "”", "—", "("})
        if qualified or not tail.strip() or (strong and i >= 2):
            winner = normalized, qualified
    return winner


def title_mentions(summary, text, keys):
    best = {}
    summarized = key(summary)
    if summarized in keys and summarized not in COMMON_TEXT:
        best[summarized] = 2
    search_text = text[:3800]
    for match in QUOTED.finditer(search_text) if any(x in search_text for x in ('"', "“", "<i>", "<em>")) else ():
        quoted = key(next(part for part in match.groups() if part is not None))
        if quoted not in keys or quoted in COMMON_TEXT or len(quoted) < 4:
            continue
        qualifies = match.start() <= 30 and bool(CLAUSE.match(text[match.end():]))
        best[quoted] = max(best.get(quoted, 0), 3 if qualifies else 1)
    for head in (summary, text[:180]):
        candidate = match_prefix(head, keys, strong=False)
        if candidate and candidate[1]:
            best[candidate[0]] = max(best.get(candidate[0], 0), 3)
    lowered = search_text.lower()
    for phrase in REVIEW_PREFIXES:
        offset = lowered.find(phrase)
        if offset < 0:
            continue
        end = offset + len(phrase)
        candidate = match_prefix(search_text[end:end+125], keys, strong=True)
        if candidate:
            best[candidate[0]] = max(best.get(candidate[0], 0), 2 if candidate[1] else 1)
    return best


def review_targets(mentions, catalog_keys, shared, work_years, keys, first_year):
    matches = {}
    for normalized, strength in mentions.items():
        in_catalog = normalized in catalog_keys
        available = keys[normalized]
        if not in_catalog and strength == 1 and (len(normalized) < 9 or len(available) > 5):
            continue
        if len(available) > 16:
            # Common titles with many competing works cannot identify a specific work
            # from their shared name. Retain corroborated anchors for that explicit title.
            available = [mid for mid in available if mid in shared]
        for mid in available:
            if year_ok(work_years[mid], first_year) and (mid not in matches or strength > matches[mid][1]):
                matches[mid] = (normalized, strength)
    return matches


def record_observation(result, key_, user, locator, score, cite_key, doc, years, risk):
    found = result.setdefault(key_, [])
    row = (user, locator, score, cite_key, doc, years, risk)
    for i, previous in enumerate(found):
        if previous[0] == user:
            if score > previous[2]:
                found[i] = row
            return
    if len(found) < 12:
        found.append(row)
    else:
        least = min(range(len(found)), key=lambda i: (found[i][2], -found[i][1]))
        if score > found[least][2]:
            found[least] = row


def initialize_review_worker(args):
    global review_worker_index
    seen, earliest, _ = load(args.work / "anchors.pickle")
    first = {asin: source_year(ts) for asin, ts in earliest.items()}
    pending, _ = inventory(args.release)
    work_years, keys, catalog_by_product = load(args.work / "review_lookup.pickle")
    review_worker_index = (pending, seen, first, work_years, keys, catalog_by_product)


def scan_reviews(args, chunk, low, high):
    pending, seen, first, work_years, keys, catalog_by_product = review_worker_index
    observations, shares = {}, {}
    product_counts, candidate_counts, blocks = Counter(), Counter(), Counter()
    current = None
    output = args.work / f"review_clues_{chunk:02d}.jsonl.gz"
    have_title, have_shared = set(), set()

    def flush(stream):
        if observations or shares:
            docs = {}
            compact = {}
            for mid, rows in observations.items():
                compact[mid] = []
                for user, rid, strength, cite, doc, years, risk in rows:
                    docs.setdefault(rid, (doc, years, risk))
                    compact[mid].append((user, rid, strength, cite))
            stream.write(json.dumps([current, compact, shares, docs], ensure_ascii=False, separators=(",", ":")) + "\n")
            blocks[current] += 1
            if observations:
                have_title.add(current)
            if shares:
                have_shared.add(current)

    with (closing(readonly(args.ods)) as conn,
          gzip.open(output.with_suffix(".part"), "wt", encoding="utf-8", compresslevel=1) as stream):
        for i, (asin, rid, user, when, score, summary, body) in enumerate(read_reviews(conn, (low, high)), 1):
            if i % 250_000 == 0:
                say(stage="SNAP review clues", chunk=chunk, scanned=i, pending_reviews=sum(product_counts.values()),
                    products_with_clues=len(have_title), shared_products=len(have_shared))
            if asin not in pending:
                continue
            if asin != current:
                flush(stream)
                current, observations, shares = asin, {}, {}
            product_counts[asin] += 1
            if not user:
                continue
            user_key = user[:20]
            if when is not None and len(body.strip()) >= 80:
                hit = seen.get(review_fingerprint(user, when, score, summary, body))
                if hit:
                    mid, anchor, other_rid = hit
                    matched = shares.setdefault(mid, {})
                    if len(matched) < 12:
                        matched[user_key] = (rid, anchor, other_rid)
            text = html.unescape(body)
            mentions = title_mentions(html.unescape(summary), text, keys)
            ids = {mid.lower() for mid in IMDB_LINK.findall(text) if mid.lower() in work_years} if "imdb." in text.lower() else ()
            catalog_keys = catalog_by_product.get(asin, ())
            if not mentions and not catalog_keys and not ids:
                continue
            normalized = " " + key(HTML_TAG.sub(" ", text[:3800]) + " " + summary) + " "
            matches = {
                k for k in catalog_keys if (" " + k + " ") in normalized
            }
            for k in matches:
                mentions[k] = max(mentions.get(k, 0), 2)
            if not mentions and not ids:
                continue
            risk = bool(PACK_REVIEW.search(text))
            years = tuple({int(x) for x in RELEASE_CLUE.findall(text[:3800])})
            for mid, (k, strength) in review_targets(mentions, catalog_keys, shares, work_years, keys, first.get(asin)).items():
                record_observation(observations, mid, user_key, rid, strength, k, normalized[:3600], years, risk)
                candidate_counts[mid] += 1
            for mid in ids:
                if year_ok(work_years[mid], first.get(asin)):
                    record_observation(observations, mid, user_key, rid, 4, "", normalized[:3600], years, risk)
                    candidate_counts[mid] += 1
        flush(stream)
    output.with_suffix(".part").replace(output)
    say(stage="review chunk complete", chunk=chunk, review_rows=sum(product_counts.values()), pending_asins=len(product_counts))
    return chunk, product_counts, candidate_counts, blocks


def stage_reviews(args):
    catalog, works, keys, _ = load(args.work / "title_index.pickle")
    catalog_keys = {asin: {r[3] for r in records if r[3] in keys} for asin, records in catalog.items()}
    dump(args.work / "review_lookup.pickle", ({mid: w[1] for mid, w in works.items()}, keys, catalog_keys))
    del catalog, works, keys, catalog_keys
    with closing(readonly(args.ods)) as conn:
        first = conn.execute("SELECT MIN(rowid) FROM review").fetchone()[0]
        last = conn.execute("SELECT MAX(rowid) FROM review").fetchone()[0]
    chunk_size = (last - first + args.workers) // args.workers
    ranges = [
        (i, start, min(last, start + chunk_size - 1))
        for i, start in enumerate(range(first, last + 1, chunk_size))
    ]
    if args.workers == 1:
        initialize_review_worker(args)
        results = [scan_reviews(args, *part) for part in ranges]
    else:
        with ProcessPoolExecutor(max_workers=args.workers, initializer=initialize_review_worker, initargs=(args,)) as pool:
            futures = [pool.submit(scan_reviews, args, *part) for part in ranges]
            results = [f.result() for f in futures]
    product_counts, candidate_counts, blocks = Counter(), Counter(), Counter()
    for _, product, candidates, review_blocks in results:
        product_counts.update(product)
        candidate_counts.update(candidates)
        blocks.update(review_blocks)
    pending, _ = inventory(args.release)
    if product_counts != {asin: meta[0] for asin, meta in pending.items()}:
        raise ValueError("Review clue scan did not cover the full pending inventory")
    dump(args.work / "review_targets.pickle", (dict(candidate_counts), dict(blocks), [i for i, *_ in results]))
    say(stage="review clues complete", review_rows=sum(product_counts.values()), pending_asins=len(product_counts),
        with_title_or_shared_clues=len(blocks), products_in_multiple_blocks=sum(n > 1 for n in blocks.values()))


def tsv_targets(path, expected, wanted):
    with gzip.open(path, "rb") as stream:
        if stream.readline().rstrip(b"\r\n").split(b"\t") != expected.encode().split():
            raise ValueError(f"Unexpected TSV header: {path}")
        for number, line in enumerate(stream, 2):
            if line[:line.find(b"\t")] in wanted:
                yield number, line.rstrip(b"\r\n").split(b"\t")


def stage_credits(args):
    catalog, works, keys, _ = load(args.work / "title_index.pickle")
    counts, _, _ = load(args.work / "review_targets.pickle")
    targets = set(counts)
    for records in catalog.values():
        for record in records:
            targets.update(keys.get(record[3], ()))
    # There is no need to keep the title index in memory during the personnel scans.
    targets = {mid.encode() for mid in targets if mid in works}
    del catalog, works, keys, counts
    people = set()
    credit_ids, characters = defaultdict(dict), defaultdict(dict)
    for number, (mid, _, person, role, _, roles) in tsv_targets(
        args.raw / "title.principals.tsv.gz", "tconst ordering nconst category job characters", targets
    ):
        if role not in {b"actor", b"actress", b"self", b"director"}:
            continue
        # The crew table, rather than a principal role, is used for full director coverage.
        if role == b"director":
            continue
        people.add(person)
        credit_ids[mid][person, "actor"] = number
        if role != b"self" and roles.startswith(b"[") and len(roles) <= 200:
            try:
                character_names = json.loads(roles)
            except (ValueError, UnicodeError):
                character_names = ()
            for character in character_names:
                if not isinstance(character, str):
                    continue
                title = key(character)
                if len(title) >= 7 and 2 <= len(title.split()) <= 4 and not any(
                    ch.isdigit() for ch in title
                ) and not title.startswith(("young ", "old ", "police ", "doctor ", "mr ", "mrs ")):
                    characters[mid][title] = (person.decode(), number)
    say(stage="IMDb principals", works=len(credit_ids), people=len(people))
    for number, (mid, directors, _) in tsv_targets(args.raw / "title.crew.tsv.gz", "tconst directors writers", targets):
        if directors == b"\\N":
            continue
        for person in directors.split(b","):
            people.add(person)
            credit_ids[mid][person, "director"] = number
    say(stage="IMDb crew", works=len(credit_ids), people=len(people))
    names = {}
    for number, row in tsv_targets(
        args.raw / "name.basics.tsv.gz", "nconst primaryName birthYear deathYear primaryProfession knownForTitles", people
    ):
        normalized = key(row[1].decode())
        if len(normalized.split()) >= 2:
            names[row[0]] = (normalized, number)
    credits = {}
    for mid, evidence in credit_ids.items():
        roles = defaultdict(list)
        for (person, role), credit_line in evidence.items():
            if person in names:
                name, name_line = names[person]
                roles[role].append((name, person.decode(), name_line, credit_line))
        if mid in characters:
            roles["character"].extend((name, person, None, line) for name, (person, line) in characters[mid].items())
        if roles:
            credits[mid.decode()] = dict(roles)
    dump(args.work / "credits.pickle", credits)
    say(stage="IMDb credit index complete", works=len(credits), people=len(names))


def merge_clue_blocks(args, blocks, chunks):
    repeated = {}
    for chunk in chunks:
        path = args.work / f"review_clues_{chunk:02d}.jsonl.gz"
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            yield from merge_stream(stream, blocks, repeated)
    for asin, (observations, shares) in repeated.items():
        yield asin, observations, shares


def merge_stream(stream, blocks, repeated):
    for line in stream:
        asin, observations, shares, docs = json.loads(line)
        for mid, rows in observations.items():
            observations[mid] = [[*row, *docs[str(row[1])]] for row in rows]
        if blocks[asin] == 1:
            yield asin, observations, shares
            continue
        a, shared = repeated.setdefault(asin, ({}, {}))
        for mid, values in observations.items():
            for value in values:
                record_observation(a, mid, *value)
        for mid, values in shares.items():
            shared.setdefault(mid, {}).update(values)


def product_credit_matches(record, credits):
    actors, directors, brands = (set(record[i]) for i in (5, 6, 7))
    found = {}
    for role, values in credits.items():
        for name, person, name_line, credit_line in values:
            if role == "director" and name in directors:
                found[person] = ("director", name, person, name_line, credit_line)
            elif role == "actor" and name in actors | brands:
                label = "actor" if name in actors else "brand_as_credited_actor"
                found.setdefault(person, (label, name, person, name_line, credit_line))
    return list(found.values())


def make_proof(mid, rules, catalog, observations, shares, credits):
    return {
        "imdb_id": mid,
        "rules": sorted(rules),
        "catalog": catalog,
        "snap": [
            {"record_number": number, "title_key": normalized, "mention_strength": strength,
             "same_work_credits": sorted(credit_names), "same_work_directors": directors,
             "same_work_characters": character_names,
             "work_year_after_title": exact_year}
            for number, strength, normalized, credit_names, directors, character_names, exact_year in observations
        ],
        "shared_review_pairs": [
            {"record_number": rec, "anchor_asin": anchor, "anchor_record_number": other}
            for rec, anchor, other in shares.values()
        ],
        "imdb_credit_locators": credits,
    }


def consider(mid, targets, observations, shared, credits, works, aliases, has_type_warning):
    kind, year, *_ = works[mid]
    exact = [r for r in targets if not r[-1] and r[0] != "ucsd_2023_parent_indirect"]
    catalog_rows, roles, strong_catalog = [], {}, False
    strong_catalog_date_exception = False
    for record in exact:
        verified_names = product_credit_matches(record, credits)
        roles.update((row[2], row) for row in verified_names)
        director = any(row[0] == "director" for row in verified_names)
        two_cast = sum(row[0] == "actor" for row in verified_names) >= 2
        strong_catalog |= director or two_cast
        strong_catalog_date_exception |= director and two_cast
        source, loc, title, clean, explicit_year, *_ = record
        catalog_rows.append({"source": source, "locator": loc, "title": title, "work_year_in_title": explicit_year,
                             "imdb_alias_line": aliases.get((clean, mid)), "matched_credits": verified_names})
    evidence = []
    primary_with_credits = credited_users = lead_count = direct = link_count = years_in_lead = packs = 0
    character_users = 0
    distinctive_characters = set()
    for _, number, strength, normalized, doc, years, risk in observations:
        matching = {}
        matched_characters = []
        for role, values in credits.items():
            for name, person, name_line, credit_line in values:
                if (" " + name + " ") not in doc:
                    continue
                if role == "character":
                    matched_characters.append(name)
                    if strength >= 2:
                        distinctive_characters.add(name)
                        roles[f"character:{name}"] = (role, name, person, name_line, credit_line)
                else:
                    matching[person] = (role, name, person, name_line, credit_line)
        for person, value in matching.items():
            roles.setdefault(person, value)
        explicit = bool(normalized and year and year in years and f" {normalized} {year} " in doc)
        direct += strength >= 2
        lead_count += strength >= 3
        link_count += strength == 4
        packs += risk and strength >= 2
        years_in_lead += explicit and strength >= 2
        credited_users += strength >= 2 and bool(matching)
        character_users += strength >= 2 and bool(matched_characters)
        primary_with_credits += strength >= 3 and len(matching) >= 2
        if strength >= 2 or matching:
            evidence.append((number, strength, normalized, set(r[1] for r in matching.values()),
                             sorted(r[1] for r in matching.values() if r[0] == "director"),
                             sorted(matched_characters), explicit))
    rules = set()
    if year is not None and strong_catalog:
        rules.add("exact_asin_catalog_title_and_imdb_credits")
    if year is not None and exact and len(shared) >= 3:
        rules.add("exact_asin_catalog_title_and_three_shared_reviews")
    if year is not None and exact and credited_users and (lead_count or direct >= 2):
        rules.add("exact_asin_catalog_and_review_title_and_imdb_credit")
    if year is not None and exact and any(r[4] == year for r in exact) and direct >= 2 and years_in_lead:
        rules.add("exact_asin_catalog_year_and_review_title_year")
    if year is not None and exact and lead_count >= 2 and len(shared) >= 2:
        rules.add("exact_asin_catalog_and_two_direct_reviews_and_shared_anchor")
    if year is not None and exact and character_users >= 2 and len(distinctive_characters) >= 2 and lead_count:
        rules.add("exact_asin_catalog_and_independent_reviews_matching_multiple_characters")
    if year is not None:
        if direct >= 3 and lead_count and len(shared) >= 3:
            rules.add("three_title_reviews_and_three_shared_reviews")
        if credited_users >= 2 and lead_count >= 2 and (primary_with_credits or years_in_lead or len(shared) >= 2):
            rules.add("two_independent_review_titles_and_multiple_same_work_credits")
        if link_count and primary_with_credits and (credited_users >= 2 or len(shared) >= 2):
            rules.add("explicit_imdb_link_with_independent_review_support")
    if has_type_warning or (not exact and packs) or (packs >= 2 and not strong_catalog):
        rules.clear()
    score = (8 * len(rules) + 4 * strong_catalog + 2 * bool(exact) + min(4, len(shared))
             + min(4, credited_users) + min(2, lead_count) + min(2, years_in_lead))
    proof = make_proof(mid, rules, catalog_rows, evidence, shared, list(roles.values()))
    proof["catalog_has_director_and_two_actors"] = strong_catalog_date_exception
    return rules, proof, score


def catalogue_director(proof):
    return any(role[0] == "director" for item in proof["catalog"] for role in item["matched_credits"])


def director_review_count(proof):
    return sum(row["mention_strength"] >= 2 and bool(row["same_work_directors"]) for row in proof["snap"])


def resolve_related_works(passed, works):
    """Disambiguate a film from adaptations/bonus material using distinct film credits."""
    winners = []
    for mid, (rules, proof) in passed.items():
        if works[mid][0] != MOVIE:
            continue
        film_review_credits = director_review_count(proof)
        exact_film_credits = catalogue_director(proof) and film_review_credits >= 2
        exact_film_anchor = len(proof["shared_review_pairs"]) >= 3 and film_review_credits >= 2
        if not (exact_film_credits or exact_film_anchor):
            continue
        related = []
        for other, (_, alternatives) in passed.items():
            if other == mid:
                continue
            if (works[other][0] not in {"videoGame", "tvEpisode", "video", "short", "tvShort"}
                    or catalogue_director(alternatives) or director_review_count(alternatives)
                    or alternatives["shared_review_pairs"]):
                break
            related.append(other)
        else:
            new_rule = "film_specific_director_disambiguates_related_works"
            proof["rules"] = sorted(rules | {new_rule})
            proof["rejected_related_work_candidates"] = sorted(related)
            winners.append((mid, (rules | {new_rule}, proof)))
    return winners[0] if len(winners) == 1 else None


def determine(records, observations, shares, before, pending_reason, keys, works, aliases, credits):
    candidates = defaultdict(list)
    for record in records:
        for mid in possible_ids(keys, works, record[3], record[4], before + 1 if before else None):
            candidates[mid].append(record)
    eligible = set(candidates) | set(observations) | set(shares)
    passed, tentative = {}, []
    flagged = (pending_reason in {"film_identity_conflicts_with_product_type", "conflicting_product_type"}
               or any(r[-1] and r[0] != "ucsd_2023_parent_indirect" for r in records))
    has_exact_catalog = any(r[0] != "ucsd_2023_parent_indirect" for rows in candidates.values() for r in rows)
    for mid in eligible:
        if mid not in works:
            continue
        year = works[mid][1]
        year_exception = before is not None and year == before + 1 and mid in candidates
        if not year_ok(year, before) and not year_exception:
            continue
        rules, proof, score = consider(
            mid, candidates.get(mid, ()), observations.get(mid, ()), shares.get(mid, {}),
            credits.get(mid, {}), works, aliases, flagged,
        )
        if year_exception:
            if rules and proof["catalog_has_director_and_two_actors"] and works[mid][0] == MOVIE:
                rules = {"exact_catalog_director_and_cast_despite_one_year_preview_offset"}
                proof["rules"] = sorted(rules)
                proof["first_snap_review_year"] = before
            else:
                rules.clear()
        if rules:
            passed[mid] = (rules, proof)
        if score or mid in candidates:
            tentative.append((score, mid, proof))
    tentative.sort(key=lambda row: (-row[0], row[1]))
    movie_candidates = [mid for _, mid, _ in tentative if works[mid][0] == MOVIE]
    if len(passed) > 1 and (separated := resolve_related_works(passed, works)):
        mid, selected = separated
        passed = {mid: selected}
    if len(passed) == 1:
        mid, (rules, proof) = next(iter(passed.items()))
        if has_exact_catalog and not proof["catalog"]:
            return "pending", "", None, movie_candidates[:6], "supported_reviews_conflict_with_catalog_title"
        if pending_reason == "ambiguous_video_or_unsupported_work_type" and works[mid][0] == MOVIE:
            return "pending", "", None, movie_candidates[:6], "previous_nonfeature_identity_needs_reconciliation"
        # Reviews may be pooled. Multiple corroborated links are a conflict even when all are films.
        competing_share = any(other != mid and len(v) >= 3 for other, v in shares.items())
        if not competing_share or "exact_asin_catalog_title_and_imdb_credits" in rules:
            kind = works[mid][0]
            status = "identified_movie" if kind == MOVIE else "identified_series" if kind in SERIES else "identified_other"
            return status, mid, proof, movie_candidates[:6], ""
        return "pending", "", None, movie_candidates[:6], "conflicting_shared_review_anchors"
    if len(passed) > 1:
        return "pending", "", None, movie_candidates[:6], "conflicting_supported_works"
    reason = ("possible_series_or_bundle" if flagged else "needs_independent_work_evidence" if tentative
              else "movie_hypothesis_without_product_evidence" if observations else "no_usable_work_clue")
    return "pending", "", None, movie_candidates[:6], reason


def assay_class(work_type):
    return "identified_movie" if work_type == MOVIE else "identified_series" if work_type in SERIES else "identified_other"


def summarize(pending, decisions):
    groups = defaultdict(Counter)
    methods, reasons = Counter(), Counter()
    for asin, (review_count, catalog, _) in pending.items():
        band = "100+" if review_count >= 100 else "10–99" if review_count >= 10 else "1–9"
        counts = groups[band, catalog]
        counts["products"] += 1
        counts["review_rows"] += review_count
        status, _, evidence, candidates, reason = decisions[asin]
        counts[status] += 1
        if status == "identified_movie":
            counts["review_rows_on_identified_movie_asins"] += review_count
            for rule in evidence["rules"]:
                methods[rule] += 1
        elif status == "pending":
            counts["pending_with_movie_candidate"] += bool(candidates)
            reasons[reason] += 1
    return [
        {"review_band": band, "catalog_in_original_snapshot": catalog, **groups[band, catalog]}
        for band in ("100+", "10–99", "1–9") for catalog in (True, False)
    ], dict(methods), dict(reasons)


def write_results(args, pending, works, decisions, sample_check, focused_check, source_counts):
    args.out.mkdir(parents=True, exist_ok=True)
    groups, methods, reasons = summarize(pending, decisions)
    totals = Counter()
    for group in groups:
        totals.update({k: v for k, v in group.items() if k not in {"review_band", "catalog_in_original_snapshot"}})
    with (
        (args.out / "all_pending_products.csv").open("w", encoding="utf-8-sig", newline="") as all_file,
        (args.out / "identified_movie_products.csv").open("w", encoding="utf-8-sig", newline="") as movie_file,
        (args.out / "identified_work_evidence.jsonl").open("w", encoding="utf-8") as evidence_file,
    ):
        columns = ("asin", "snap_review_rows", "catalog_in_original_snapshot", "decision", "imdb_id",
                   "title", "title_type", "work_year", "imdb_title_basics_line", "evidence_rules",
                   "snap_evidence_record_numbers", "candidate_movie_imdb_ids", "pending_reason")
        every_writer, movie_writer = (csv.DictWriter(f, fieldnames=columns) for f in (all_file, movie_file))
        every_writer.writeheader()
        movie_writer.writeheader()
        for asin in sorted(pending, key=lambda x: (-pending[x][0], x)):
            count, catalog, _ = pending[asin]
            status, mid, proof, candidates, reason = decisions[asin]
            kind, year, title, _, line, _ = works.get(mid, ("", None, "", "", "", ""))
            if proof:
                kind = kind or proof.get("manual_work_type", "")
                title = title or proof.get("manual_title", "")
                proof = {"asin": asin, "decision": status, "title_basics_line": line, **proof}
                evidence_file.write(json.dumps(proof, ensure_ascii=False, separators=(",", ":")) + "\n")
            row = dict(zip(columns, (asin, count, catalog, status, mid, title, kind, year, line,
                                     ";".join(proof["rules"]) if proof else "",
                                     ";".join(sorted({str(r["record_number"]) for r in proof.get("snap", [])} |
                                                     {str(r["record_number"]) for r in proof.get("shared_review_pairs", [])}))
                                     if proof else "",
                                     ";".join(candidates), reason)))
            every_writer.writerow(row)
            if status == "identified_movie":
                movie_writer.writerow(row)
    provenance = args.work / "source_provenance.json"
    manifest = {
        "version": VERSION,
        "source_release": str(args.release),
        "groups": groups,
        "total": dict(totals),
        "distinct_identified_movies": len({decision[1] for decision in decisions.values() if decision[0] == "identified_movie"}),
        "evidence_rule_counts_overlapping": methods,
        "remaining_reasons": reasons,
        "previous_sixty_case_sample_before_reuse": sample_check,
        "focused_individual_evidence_review": focused_check,
        "source_coverage": source_counts,
        "source_files": json.loads(provenance.read_text(encoding="utf-8")) if provenance.is_file() else {},
        "scope": "Historical ASIN-to-work evidence. Associated SNAP row totals are not verified film reviews or edition equivalence.",
    }
    (args.out / "summary.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    say(**manifest)


CASE_STATUSES = {"确认电影": "identified_movie", "确认剧集": "identified_series",
                 "其他明确类别": "identified_other", "仍待确认": "pending"}


def reviewed_decision(row, prior, works, rule):
    status, old_work, proof, suggestions, _ = prior
    expected = CASE_STATUSES[row["decision"]]
    work = row["imdb_title_id"]
    if expected == "pending":
        return expected, "", None, suggestions, "case_review_evidence_insufficient"
    if expected == "identified_movie" and (work not in works or works[work][0] != MOVIE):
        raise ValueError(f"Individually reviewed movie is missing from IMDb work index: {row['asin']}")
    verified = {
        "rules": [rule], "imdb_id": work, "individual_evidence_review": "AI",
        "manual_title": row["work_title"], "manual_work_type": row["work_type_or_category"],
        "snap": [{"record_number": int(number)} for number in row["snap_review_record_numbers"].split(";") if number],
        "catalog_locators": row["local_catalog_locators"],
        "source_urls": row["evidence_urls"], "basis": row["decision_basis"],
    }
    if status == expected and old_work == work and proof:
        verified["rules"].extend(proof["rules"])
        verified["batch_corroboration"] = proof
    return expected, work, verified, suggestions, ""


def stage_resolve(args):
    pending, _ = inventory(args.release)
    catalog, works, keys, aliases = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    _, first, _ = load(args.work / "anchors.pickle")
    _, blocks, chunks = load(args.work / "review_targets.pickle")
    decisions = {}
    for index, (asin, reviews, shares) in enumerate(merge_clue_blocks(args, blocks, chunks), 1):
        decisions[asin] = determine(catalog.get(asin, ()), reviews, shares, source_year(first.get(asin)),
                                    pending[asin][2], keys, works, aliases, credits)
        if index % 30_000 == 0:
            say(stage="evidence agreement", products=index)
    for asin in pending.keys() - decisions.keys():
        decisions[asin] = determine(catalog.get(asin, ()), {}, {}, source_year(first.get(asin)),
                                    pending[asin][2], keys, works, aliases, credits)
    holdout = Counter()
    disagreements = []
    if args.sample and args.sample.is_file():
        with args.sample.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                asin = row["asin"]
                if asin not in pending:
                    continue
                old, mid, *_ = decisions[asin]
                expected = CASE_STATUSES[row["decision"]]
                work = row["imdb_title_id"]
                holdout[expected + ":" + old] += 1
                if (expected != old and old != "pending") or (work and mid and mid != work):
                    disagreements.append({"asin": asin, "previous_case": expected, "batch": old,
                                          "reviewed_imdb_id": work, "batch_imdb_id": mid})
                decisions[asin] = reviewed_decision(row, decisions[asin], works, "previous_individual_evidence_review")
    focused = Counter()
    review_path = args.focused_review or args.out / "focused_evidence_review.csv"
    if review_path.is_file():
        reviewed = set()
        with review_path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                asin = row["asin"]
                if asin not in pending or asin in reviewed:
                    raise ValueError(f"Unexpected or repeated ASIN in focused evidence review: {asin}")
                reviewed.add(asin)
                old = decisions[asin]
                final = reviewed_decision(row, old, works, "focused_individual_evidence_review")
                decisions[asin] = final
                focused[old[0] + ":" + final[0]] += 1
    if set(decisions) != set(pending):
        raise ValueError("Decisions do not cover the pending inventory")
    write_results(args, pending, works, decisions, {"cross_tabulation": dict(holdout), "disagreements": disagreements},
                  dict(focused),
                  {"catalog_asins_with_usable_title": len(catalog), "review_rows_scanned_for_pending": sum(x[0] for x in pending.values()),
                   "asins_with_review_evidence_blocks": len(blocks), "imdb_exact_and_alias_keys": len(keys),
                   "imdb_historical_work_rows": len(works), "imdb_alias_edges": len(aliases)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("anchors", "index", "reviews", "credits", "resolve"))
    parser.add_argument("--release", type=Path, default=RELEASE)
    parser.add_argument("--ods", type=Path, default=ODS)
    parser.add_argument("--raw", type=Path, default=ODS.parent / "raw")
    parser.add_argument("--akas", type=Path)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1, help="Concurrent SNAP review scan processes")
    parser.add_argument("--out", type=Path, default=ROOT / "reports/course_requirements_audit/full_pending_identification")
    parser.add_argument("--sample", type=Path, default=ROOT / "reports/course_requirements_audit/stratified_sample/reviewed_cases.csv")
    parser.add_argument("--focused-review", type=Path, help="Optional table of additional individual evidence decisions")
    args = parser.parse_args()
    if args.workers < 1 or args.workers > 12:
        parser.error("--workers must be between 1 and 12")
    args.work.mkdir(parents=True, exist_ok=True)
    globals()[f"stage_{args.phase}"](args)


if __name__ == "__main__":
    main()
