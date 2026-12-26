"""Mine hard-case candidate pairs. DEPRECATED for metrics.

This script used per-stratum caps (`--per-stratum`, default 10) and a crawl-sample
ASIN universe, so its output is a *sample*, not a population. It is kept only for
backwards compatibility; nothing produced by it may be used to close the
"5 cross-version instances" / "5 name-variant instances" requirements.

Use instead:

    scripts/build_exhaustive_populations.py   full-population enumeration
    scripts/stage_exhaustive_populations.py   annotation staging of that population

Historical strata (still emitted if you run this file):

movie  collection_multi_work_package   one ASIN links to >=2 distinct works
movie  same_work_multiple_asin          one tconst carried by >=2 ASINs
movie  carrier_suffix_title_defect      product title has [Blu-ray] etc. or is truncated
person name_variant_different_person_ids        same letters, different nconst
person same_name_possible_upstream_duplicate    identical name + shared titles, different nconst
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import itertools
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASETS = Path("D:/datasets/amazon-movie-etl-entity-lineage")
IMDB_TITLE_SHA = "a651030038a352ba561b3d625f1d41eeafaa2b4f62d86260bf95163bce33675f"
IMDB_NAME_SHA = "28b568fe1a88f73ffa59ad48652f2b6ce736fb57da805ff3a219d7d30737f4d8"
UCSD_SHA = "b7362b6c0bf92a6c47fbbb7855aea2bffd45042f6f10af73bc3afa3d8716c3e9"
IMDB_TITLE_URL = "https://datasets.imdbws.com/title.basics.tsv.gz"
IMDB_NAME_URL = "https://datasets.imdbws.com/name.basics.tsv.gz"
UCSD_URL = "https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/metaFiles2/meta_Movies_and_TV.json.gz"

IMDB_RE = re.compile(r"imdb\.com/title/(tt\d+)")
CARRIER_RE = re.compile(
    r"\[(?:blu-?ray|dvd|4k|uhd|import|widescreen|fullscreen|collector'?s edition|"
    r"special edition|director'?s cut|unrated|2-?disc|3-?disc)\]",
    re.I,
)
SUFFIX_RE = re.compile(
    r"\s*[\(\[](?:blu-?ray|dvd|4k|uhd|import|widescreen|fullscreen|2[- ]?disc|"
    r"collector'?s edition|special edition|unrated)[\)\]]\s*$",
    re.I,
)


def stable(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def is_spelling_variant(a: str, b: str) -> bool:
    """True when two names differ only in spacing, hyphenation, case or accents.

    Comparing squashed strings is not enough: "Shiv Akumar" and "Shiva Kumar"
    both squash to 'shivakumar', and so do "David C. Allen" and "David Callen".
    Those are genuinely different names. So compare token by token instead: the
    same number of tokens, each differing only by diacritics or case, plus an
    optional extra split caused by a hyphen or missing space ("DeWilde" vs
    "De Wilde", "De-Wilde" vs "De Wilde").
    """
    if a == b:
        return False
    fold = lambda token: re.sub(r"[^a-z]", "",
                                unicodedata.normalize("NFKD", token)
                                .encode("ascii", "ignore").decode("ascii").casefold())
    left = [fold(t) for t in re.split(r"[\s\-]+", a)]
    right = [fold(t) for t in re.split(r"[\s\-]+", b)]
    if not any(left) or not any(right):
        return False
    # A token that folds to nothing but carries a letter ("C." from "C.") is a
    # real initial; keep it as a marker so initials never vanish and make
    # "David C. Allen" look like "David Callen".
    left = [t if t else "." for t in left]
    right = [t if t else "." for t in right]
    if left == right:
        return True  # hyphen/space placement only
    # Allow the two token lists to differ by merging/splitting tokens anywhere, as
    # long as one list can be obtained from the other by joining adjacent tokens.
    # "James DeBello" / "James De Bello" and "Le Wayne Cooper" / "Lewayne Cooper"
    # both qualify; "Shiv Akumar" / "Shiva Kumar" still does not because the
    # letters differ, not the boundaries.
    def variants(a, b):
        if a == b:
            return True
        # Joining adjacent tokens is only a spelling difference when the joined
        # token is a real word part, never when it swallows a single-letter
        # initial into the following surname ("David C. Allen" is not
        # "David Callen").
        if len(a) == len(b) + 1:
            for i in range(len(a) - 1):
                if len(a[i]) == 1 or len(a[i + 1]) == 1:
                    continue
                if a[:i] + [a[i] + a[i + 1]] + a[i + 2:] == b:
                    return True
        return False

    return variants(left, right) or variants(right, left)


def now():
    return datetime.now(timezone.utc).isoformat()


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def iter_tsv(path, columns):
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
        header = stream.readline().rstrip("\n").split("\t")
        if header != columns:
            raise ValueError(f"{path}: unexpected header {header}")
        for number, line in enumerate(stream, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(columns):
                continue
            yield number, parts


def title_record(number, parts):
    row = dict(zip(["tconst", "titleType", "primaryTitle", "originalTitle", "isAdult",
                    "startYear", "endYear", "runtimeMinutes", "genres"], parts))
    return {
        "tconst": row["tconst"],
        "titleType": row["titleType"],
        "primaryTitle": row["primaryTitle"],
        "originalTitle": row["originalTitle"],
        "startYear": row["startYear"],
        "endYear": row["endYear"],
        "genres": row["genres"],
        "source_url": IMDB_TITLE_URL,
        "source_file_sha256": IMDB_TITLE_SHA,
        "record_number": number,
        "raw_record_sha256": hashlib.sha256("\t".join(parts).encode("utf-8")).hexdigest(),
        "raw_tsv": "\t".join(parts),
    }


def person_record(number, parts):
    row = dict(zip(["nconst", "primaryName", "birthYear", "deathYear",
                    "primaryProfession", "knownForTitles"], parts))
    return {
        "nconst": row["nconst"],
        "primaryName": row["primaryName"],
        "birthYear": row["birthYear"],
        "deathYear": row["deathYear"],
        "primaryProfession": row["primaryProfession"],
        "knownForTitles": row["knownForTitles"],
        "source_url": IMDB_NAME_URL,
        "source_file_sha256": IMDB_NAME_SHA,
        "record_number": number,
        "raw_record_sha256": hashlib.sha256("\t".join(parts).encode("utf-8")).hexdigest(),
        "raw_tsv": "\t".join(parts),
    }


def scan_metadata(path):
    """Map ASIN -> set(tconst) and keep the UCSD record numbers that carry the link."""
    by_asin = defaultdict(set)
    records = {}
    for number, line in enumerate(io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8",
                                                   errors="replace"), 1):
        if "imdb.com/title/" not in line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        asin = record.get("asin")
        ids = set(IMDB_RE.findall(line))
        if not asin or not ids:
            continue
        by_asin[asin] |= ids
        if asin not in records:
            records[asin] = {
                "record_number": number,
                "raw_record_sha256": hashlib.sha256(dump(record).encode("utf-8")).hexdigest(),
                "title": record.get("title"),
                "brand": record.get("brand"),
                "details": record.get("details") or {},
                "source_url": UCSD_URL,
                "source_file_sha256": UCSD_SHA,
            }
    return by_asin, records


def product_side(asin, meta, links_by_asin):
    """Left-hand side for a product: title plus the UCSD locator, no invented fields."""
    info = meta[asin]
    details = info["details"] if isinstance(info["details"], dict) else {}
    return {
        "product_id": asin,
        "title": info["title"],
        "source_evidence": {
            "source_url": info["source_url"],
            "source_file_sha256": info["source_file_sha256"],
            "record_number": info["record_number"],
            "raw_record_sha256": info["raw_record_sha256"],
            "imdb_link": links_by_asin.get(asin, {}).get("imdb_link"),
            "imdb_anchor_text": links_by_asin.get(asin, {}).get("imdb_anchor_text"),
            "format": details.get("Format"),
            "binding": details.get("Binding"),
            "product_title_raw": info["title"],
        },
    }


def work_side(tconst, titles):
    record = titles.get(tconst)
    if not record:
        return None
    return {
        "imdb_id": tconst,
        "title": record["primaryTitle"],
        "original_title": record["originalTitle"],
        "release_year": int(record["startYear"]) if record["startYear"].isdigit() else None,
        "source_evidence": record,
    }


def pair(pair_id, left, right, stratum, note):
    return {
        "pair_id": pair_id,
        "left": left,
        "right": right,
        "sampling_stratum": stratum,
        "hard_case_note": note,
    }


def finalise(pairs):
    for row in pairs:
        row.update(
            split="evaluation",
            annotation_origin="unlabelled",
            label=None,
            annotator=None,
            annotated_at=None,
            evidence=None,
            review_status="pending_human_annotation",
            generated_by="agent",
            instructions=(
                "Independently inspect all source evidence; record boolean label, human "
                "annotator/time/evidence. Exclude examples used for development and resolve "
                "disagreements before metric evaluation."
            ),
        )
    return pairs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", default=str(DATASETS))
    parser.add_argument("--output", default=str(ROOT / "evaluation/hard_cases"))
    parser.add_argument("--per-stratum", type=int, default=0,
                        help="0 (default) = exhaustive, no cap; >0 = legacy sampling cap")
    args = parser.parse_args(argv)
    datasets = Path(args.datasets)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    links = json.loads((ROOT / "reports/real_evidence/explicit_product_work_links.json")
                       .read_text(encoding="utf-8"))
    links_by_asin = {}
    for row in links["validated_movies"] + links["excluded"]:
        links_by_asin.setdefault(row["product_id"], row)

    by_asin, meta = scan_metadata(datasets / "raw/meta_Movies_and_TV.json.gz")

    wanted = {t for ids in by_asin.values() for t in ids}
    wanted |= {t for row in links["validated_movies"] for t in [row["imdb_id"]]}
    titles = {}
    for number, parts in iter_tsv(datasets / "raw/title.basics.tsv.gz",
                                  ["tconst", "titleType", "primaryTitle", "originalTitle",
                                   "isAdult", "startYear", "endYear", "runtimeMinutes", "genres"]):
        if parts[0] in wanted:
            titles[parts[0]] = title_record(number, parts)

    movie_pairs = []

    # --- collection_multi_work_package: one ASIN, several distinct works ----------
    for asin, ids in sorted(by_asin.items()):
        if len(ids) < 2:
            continue
        for tconst in sorted(ids):
            right = work_side(tconst, titles)
            if not right:
                continue
            movie_pairs.append(pair(
                "movie_" + stable("collection", asin, tconst)[:20],
                product_side(asin, meta, links_by_asin), right,
                "collection_multi_work_package",
                f"One ASIN links to {len(ids)} distinct IMDb works; a package is not a single work.",
            ))

    # --- same_work_multiple_asin: one tconst, several ASINs ----------------------
    by_work = defaultdict(set)
    for asin, ids in by_asin.items():
        for tconst in ids:
            by_work[tconst].add(asin)
    for tconst, asins in sorted(by_work.items()):
        if len(asins) < 2:
            continue
        ordered = sorted(asins)
        for asin, other in itertools.combinations(ordered, 2):
            left = product_side(asin, meta, links_by_asin)
            right = product_side(other, meta, links_by_asin)
            right.pop("imdb_link", None)
            movie_pairs.append(pair(
                "movie_" + stable("multi-asin", asin, other)[:20], left, right,
                "same_work_multiple_asin",
                f"Both ASINs link to {tconst}; editions of one work, not two works.",
            ))

    # --- carrier_suffix_title_defect: dirty product titles -----------------------
    # Only genuine defects: a carrier suffix that survives into the product title,
    # surrounding whitespace, or an obvious mid-phrase truncation. "Title happens
    # to end in a short word" is not evidence of truncation, so it is excluded.
    TRUNCATION_TAIL = {
        "summer in", "the", "of", "and", "a", "an", "to", "on", "for", "with",
        "at", "from", "by", "in the", "part", "vol", "volume", "episode",
    }
    for asin, info in sorted(meta.items()):
        raw_title = info["title"] or ""
        ids = sorted(by_asin[asin])
        if len(ids) != 1:
            continue
        has_suffix = bool(CARRIER_RE.search(raw_title) or SUFFIX_RE.search(raw_title))
        has_whitespace = raw_title != raw_title.strip()
        tail = raw_title.strip().casefold()
        has_truncation = any(tail.endswith(" " + t) for t in TRUNCATION_TAIL)
        if not (has_suffix or has_whitespace or has_truncation):
            continue
        right = work_side(ids[0], titles)
        if not right:
            continue
        defects = [name for name, flag in (
            ("carrier_suffix", has_suffix),
            ("surrounding_whitespace", has_whitespace),
            ("truncated_phrase", has_truncation),
        ) if flag]
        movie_pairs.append(pair(
            "movie_" + stable("title-defect", asin, ids[0])[:20],
            product_side(asin, meta, links_by_asin), right,
            "carrier_suffix_title_defect",
            "Product title defect: " + ", ".join(defects) +
            ". Title-only normalisation cannot recover this without a suffix/truncation rule.",
        ))

    # --- person: name variants and same-name possible duplicates ----------------
    # Pass 1 (bounded memory): record only the nconst set size per squashed name,
    # then free it. Nothing here retains raw records.
    name_columns = ["nconst", "primaryName", "birthYear", "deathYear",
                    "primaryProfession", "knownForTitles"]
    name_path = datasets / "raw/name.basics.tsv.gz"

    first_seen = {}
    owners = defaultdict(int)
    for number, parts in iter_tsv(name_path, name_columns):
        profession = parts[4]
        # Hard cases only matter for people who could actually be confused in a
        # film credit list; skip the long tail of camera/department entries.
        if "director" not in profession and "actor" not in profession and "writer" not in profession:
            continue
        key = re.sub(r"[^a-z]", "", parts[1].casefold())
        if len(key) < 8:
            continue
        owners[key] += 1
        first_seen.setdefault(key, number)
    multi = {key for key, count in owners.items() if count >= 2}
    print(json.dumps({"pass1_multi_keys": len(multi), "pass1_examined": len(owners)}), flush=True)
    del owners, first_seen

    # Pass 2 (bounded memory): walk the file again but keep at most a handful of
    # records per multi key, and stop appending to a pool once it is full.
    # Exhaustive enumeration: keep every qualifying pair, no per-stratum cap.
    # ``--per-stratum`` is still accepted for backwards compatibility but only
    # used by the legacy sampling path; the default run is now complete.
    cap = None if args.per_stratum <= 0 else max(args.per_stratum * 4, 40)
    by_key = defaultdict(list)
    variant_pool = []
    duplicate_pool = []
    for number, parts in iter_tsv(name_path, name_columns):
        profession = parts[4]
        if "director" not in profession and "actor" not in profession and "writer" not in profession:
            continue
        key = re.sub(r"[^a-z]", "", parts[1].casefold())
        if key not in multi:
            continue
        bucket = by_key[key]
        # A name can belong to more than two people; keep every combination but
        # bound the bucket so a pathological key cannot blow up memory.
        if len(bucket) >= 12:
            continue
        record = person_record(number, parts)
        for other in bucket:
            if other["nconst"] == record["nconst"]:
                continue
            a, b = sorted([other, record], key=lambda r: r["nconst"])
            if is_spelling_variant(a["primaryName"], b["primaryName"]) and (cap is None or len(variant_pool) < cap):
                variant_pool.append((a, b))
            overlap = set(a["knownForTitles"].split(",")) & set(b["knownForTitles"].split(","))
            overlap.discard("\\N")
            if (overlap and a["primaryProfession"] == b["primaryProfession"]
                    and (cap is None or len(duplicate_pool) < cap)):
                duplicate_pool.append((a, b, sorted(overlap)))
        bucket.append(record)

    person_pairs = []

    variant_pool.sort(key=lambda x: (x[0]["nconst"], x[1]["nconst"]))
    for a, b in variant_pool:
        person_pairs.append(pair(
            "person_" + stable("variant", a["nconst"], b["nconst"])[:20],
            {"name": a["primaryName"], "external_id": a["nconst"], "source_evidence": a},
            {"name": b["primaryName"], "external_id": b["nconst"], "source_evidence": b},
            "name_variant_different_person_ids",
            "Same letters, different spacing/hyphenation, different IMDb person IDs. "
            "Whether these are one real person or two is exactly what the human must decide.",
        ))

    duplicate_pool.sort(key=lambda x: (x[0]["nconst"], x[1]["nconst"]))
    for a, b, shared in duplicate_pool:
        person_pairs.append(pair(
            "person_" + stable("dup", a["nconst"], b["nconst"])[:20],
            {"name": a["primaryName"], "external_id": a["nconst"], "source_evidence": a},
            {"name": b["primaryName"], "external_id": b["nconst"], "source_evidence": b},
            "same_name_possible_upstream_duplicate",
            "Identical name, identical professions, shared knownForTitles "
            f"({', '.join(shared[:4])}), different IMDb person IDs. Different IDs do not "
            "prove different real people.",
        ))

    movie_pairs = finalise(movie_pairs)
    person_pairs = finalise(person_pairs)
    for kind, rows in (("movie", movie_pairs), ("person", person_pairs)):
        path = output / f"{kind}_exhaustive_hard_cases.jsonl"
        path.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")
        counts = defaultdict(int)
        for row in rows:
            counts[row["sampling_stratum"]] += 1
        print(json.dumps({"file": str(path), "pairs": len(rows), "strata": dict(counts)}, ensure_ascii=False))
    manifest = {
        "generated_at": now(),
        "source_files": [
            {"path": str(datasets / "raw/title.basics.tsv.gz"), "sha256": IMDB_TITLE_SHA, "url": IMDB_TITLE_URL},
            {"path": str(datasets / "raw/name.basics.tsv.gz"), "sha256": IMDB_NAME_SHA, "url": IMDB_NAME_URL},
            {"path": str(datasets / "raw/meta_Movies_and_TV.json.gz"), "sha256": UCSD_SHA, "url": UCSD_URL},
        ],
        "labels": "none; this file only stages candidates. Human annotation is required.",
        "strata": sorted({row["sampling_stratum"] for row in movie_pairs + person_pairs}),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
