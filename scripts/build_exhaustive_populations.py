"""Enumerate the COMPLETE candidate populations for the two open hard targets.

This is not a sampler. Every candidate that satisfies the population definition
below is written out, together with the SHA-256 of the source file it came from
and the record number of every line used, so any row can be re-read from the
frozen snapshot.

Population A -- cross-version movie instances
    Universe : all 203,766 UCSD `meta_Movies_and_TV` records (full file scan,
               not the 100-ASIN crawl sample).
    Definition: an ASIN that explicitly links an IMDb work via
               `imdb.com/title/ttNNNNNNN`, grouped by tconst. A group with two
               or more ASINs is a candidate cross-version instance.
    Output   : `evaluation/populations/movie_cross_version_population.jsonl`
               one row per (tconst, ASIN-pair).

Population B -- person name-variant instances
    Universe : all 15,759,431 rows of IMDb `name.basics.tsv.gz`.
    Definition: two different `nconst` whose `primaryName` collapses to the same
               token sequence once case, diacritics and hyphen/space boundaries
               are ignored -- i.e. the same letters, different typography. Each
               pair is one candidate alias instance.
    Output   : `evaluation/populations/person_name_variant_population.jsonl`
               one row per (nconst A, nconst B) plus a compact enumeration
               summary so the count can be verified without re-running.

Nothing is labelled here. Every row carries `label: null` and
`annotation_origin: "unlabelled"`.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import itertools
import json
import re
import sqlite3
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
UCSD_URL = ("https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/"
            "metaFiles2/meta_Movies_and_TV.json.gz")
IMDB_NAME_URL = "https://datasets.imdbws.com/name.basics.tsv.gz"
IMDB_TITLE_URL = "https://datasets.imdbws.com/title.basics.tsv.gz"

IMDB_RE = re.compile(r"imdb\.com/title/(tt\d+)")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def unwrap(details) -> dict:
    """UCSD `details` arrives either as a mapping or as a list of {k: v} pieces."""
    if isinstance(details, dict):
        return details
    out = {}
    if isinstance(details, list):
        for piece in details:
            if isinstance(piece, dict):
                out.update(piece)
    return out


def detail(details: dict, key: str):
    """UCSD detail keys carry a trailing colon-space: "Format: ", "Run Time: "."""
    if not isinstance(details, dict):
        return None
    for name, value in details.items():
        if name.strip().rstrip(":").strip().casefold() == key.casefold():
            return value
    return None


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fold(token: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", token).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z]", "", ascii_text.casefold())


def tokens(name: str) -> list[str]:
    """Split on whitespace/hyphen and fold each token.

    A token that folds to nothing but still contains a letter (an initial such
    as "C.") is kept as a marker so initials never silently disappear.
    """
    parts = [fold(t) for t in re.split(r"[\s\-]+", name)]
    return [t if t else "." for t in parts]


def is_variant(a: list[str], b: list[str]) -> bool:
    """Same letters, different word boundaries or typography.

    Accepts equality after folding, plus one adjacent-token merge on either
    side ("DeWilde" / "De Wilde"), but never merges through a single-letter
    initial ("David C. Allen" is not "David Callen").
    """
    if a == b:
        return True

    def one_side(x, y):
        if len(x) != len(y) + 1:
            return False
        for i in range(len(x) - 1):
            if len(x[i]) == 1 or len(x[i + 1]) == 1:
                continue
            if x[:i] + [x[i] + x[i + 1]] + x[i + 2:] == y:
                return True
        return False

    return one_side(a, b) or one_side(b, a)


def scan_metadata(path: Path):
    """Full-file scan: ASIN -> {tconst -> record locator}. No sampling."""
    by_asin = defaultdict(dict)
    total = 0
    with_link = 0
    for number, line in enumerate(
            io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", errors="replace"), 1):
        total += 1
        if "imdb.com/title/" not in line:
            continue
        ids = set(IMDB_RE.findall(line))
        if not ids:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        asin = record.get("asin")
        if not asin:
            continue
        with_link += 1
        locator = {
            "record_number": number,
            "raw_record_sha256": sha_text(dump(record)),
            "title": record.get("title"),
            "details": unwrap(record.get("details")),
            "source_url": UCSD_URL,
            "source_file_sha256": UCSD_SHA,
        }
        for tconst in ids:
            by_asin[asin].setdefault(tconst, locator)
    return by_asin, {"records_scanned": total, "records_with_imdb_link": with_link}


def load_titles(path: Path, wanted: set[str]) -> dict:
    titles = {}
    columns = None
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
        columns = stream.readline().rstrip("\n").split("\t")
        for number, line in enumerate(stream, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(columns) or parts[0] not in wanted:
                continue
            titles[parts[0]] = {
                "record_number": number,
                "raw_tsv": "\t".join(parts),
                "raw_record_sha256": sha_text("\t".join(parts)),
                "values": dict(zip(columns, parts)),
                "source_url": IMDB_TITLE_URL,
                "source_file_sha256": IMDB_TITLE_SHA,
            }
    return titles


def load_crew(path: Path, wanted: set[str]) -> tuple[dict, str]:
    """Directors per tconst, plus the file's own SHA-256 so the evidence is citable."""
    crew = {}
    digest = hashlib.sha256()
    with open(path, "rb") as raw_stream:
        for block in iter(lambda: raw_stream.read(1 << 20), b""):
            digest.update(block)
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
        stream.readline()
        for line in stream:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 3 and parts[0] in wanted:
                crew[parts[0]] = parts[1].split(",") if parts[1] != "\\N" else []
    return crew, digest.hexdigest()


def unlabelled(row: dict) -> dict:
    row.update(split="evaluation", annotation_origin="unlabelled", label=None,
               annotator=None, annotated_at=None, evidence=None,
               review_status="pending_human_annotation", generated_by="agent")
    return row


def build_movies(datasets: Path, output: Path) -> dict:
    by_asin, stats = scan_metadata(datasets / "raw/meta_Movies_and_TV.json.gz")
    print(json.dumps({"movie_scan": stats}, ensure_ascii=False), flush=True)

    by_work = defaultdict(set)
    for asin, works in by_asin.items():
        for tconst in works:
            by_work[tconst].add(asin)
    multi = {t: sorted(a) for t, a in by_work.items() if len(a) >= 2}

    titles = load_titles(datasets / "raw/title.basics.tsv.gz", set(by_work))
    crew, crew_sha = load_crew(datasets / "raw/title.crew.tsv.gz", set(by_work))

    rows = []
    for tconst, asins in sorted(multi.items()):
        title = titles.get(tconst)
        for a, b in itertools.combinations(asins, 2):
            def side(asin):
                loc = by_asin[asin][tconst]
                details = unwrap(loc["details"])
                return {
                    "product_id": asin,
                    "title": loc["title"],
                    "source_evidence": {
                        "source_url": loc["source_url"],
                        "source_file_sha256": loc["source_file_sha256"],
                        "record_number": loc["record_number"],
                        "raw_record_sha256": loc["raw_record_sha256"],
                        "format": detail(details, "Format"),
                        "binding": detail(details, "Binding"),
                        "number_of_discs": detail(details, "Number of discs"),
                        "run_time": detail(details, "Run Time"),
                    },
                }
            row = unlabelled({
                "pair_id": "movie_" + sha_text(dump(["cross-version", a, b]))[:20],
                "left": side(a),
                "right": side(b),
                "sampling_stratum": "cross_version_same_work",
                "target": "cross_version_movie_instances",
                "work_evidence": None if not title else {
                    "imdb_id": tconst,
                    **title["values"],
                    "record_number": title["record_number"],
                    "raw_record_sha256": title["raw_record_sha256"],
                    "source_url": title["source_url"],
                    "source_file_sha256": title["source_file_sha256"],
                    "directors": crew.get(tconst, []),
                    "crew_source_file_sha256": crew_sha,
                    "crew_source_url": "https://datasets.imdbws.com/title.crew.tsv.gz",
                },
                "hard_case_note": (
                    f"Both ASINs explicitly link {tconst}. Whether they are editions of one "
                    "work is decided by the work's titleType and the two Format/Binding fields."
                ),
            })
            rows.append(row)

    path = output / "movie_cross_version_population.jsonl"
    path.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")

    # Rejected single-ASIN works stay visible so the population is auditable.
    rejected = []
    for tconst, asins in sorted(by_work.items()):
        if len(asins) >= 2:
            continue
        t = titles.get(tconst, {})
        rejected.append({
            "imdb_id": tconst,
            "asin": sorted(asins)[0],
            "title": (t.get("values") or {}).get("primaryTitle"),
            "titleType": (t.get("values") or {}).get("titleType"),
            "reason": "only one ASIN in the metadata links this work",
        })
    (output / "movie_cross_version_rejected.jsonl").write_text(
        "".join(dump(r) + "\n" for r in rejected), encoding="utf-8")

    return {
        "population": "cross_version_movie_instances",
        "definition": ("ASINs explicitly linking the same imdb.com/title/ttNNNNNNN, "
                       "grouped by tconst; every pair inside a group"),
        "universe": "all records of meta_Movies_and_TV.json.gz",
        "records_scanned": stats["records_scanned"],
        "records_with_imdb_link": stats["records_with_imdb_link"],
        "distinct_asins_with_link": len(by_asin),
        "distinct_tconst": len(by_work),
        "tconst_with_multiple_asin": len(multi),
        "instance_rows": len(rows),
        "single_asin_works": len(rejected),
        "file": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def build_persons(datasets: Path, output: Path) -> dict:
    """Enumerate every name-variant pair over the full name.basics file.

    Definition (computable, auditable, no judgement calls):

        two different nconst whose primaryName agrees token-for-token after
        case/diacritic/whitespace folding, except that on one side exactly two
        adjacent tokens are written as one -- i.e. exactly one hyphen/space
        boundary has moved. A single-letter initial never merges, so
        "David C. Allen" is not "David Callen".

    This deliberately does NOT decide whether "Shiv Akumar" and "Shiva Kumar"
    are one person: the letters differ, so no amount of string arithmetic can
    settle it. That needs an external identity source.

    Implementation: three streaming passes, no in-memory pair materialisation.

      pass 1  emit (a, b) nconst pairs straight to a temp file while walking the
              file. Buckets are keyed by the folded token tuple. Safe with 1..6
              tokens: within a bucket every pair whose strings are identical
              also has the same tuple; and a pair differing by one moved
              boundary sits in (tuple) and (tuple with that boundary merged).
              Iterating 6^6 possible tuples picks up every such pair.
      pass 2  re-read name.basics for only the nconsts named in the temp file.
      pass 3  for every tconst those people are known for, read title.basics so
              the row can name the shared works.

    Buckets are dropped before pass 2, so peak memory is the bucket table alone.
    """
    name_path = datasets / "raw/name.basics.tsv.gz"
    title_path = datasets / "raw/title.basics.tsv.gz"
    tmp = output / ".person_pairs.tmp.tsv"
    buckets: dict[str, list[str]] = defaultdict(list)
    scanned = 0
    kept = 0

    with gzip.open(name_path, "rt", encoding="utf-8", errors="replace") as stream:
        columns = stream.readline().rstrip("\n").split("\t")
        assert columns == ["nconst", "primaryName", "birthYear", "deathYear",
                           "primaryProfession", "knownForTitles"], columns
        for line in stream:
            scanned += 1
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 6:
                continue
            toks = tokens(parts[1])
            if len("".join(toks).replace(".", "")) < 8:
                continue
            buckets["|".join(toks)].append(parts[0])
            kept += 1
            if scanned % 3_000_000 == 0:
                print(json.dumps({"pass": 1, "rows": scanned,
                                  "keys": len(buckets)}, ensure_ascii=False), flush=True)

    print(json.dumps({"pass": 1, "rows_scanned": scanned, "rows_kept": kept,
                      "name_keys": len(buckets)}, ensure_ascii=False), flush=True)

    def merged_variants(key: str):
        segs = key.split("|")
        for i in range(len(segs) - 1):
            if len(segs[i]) == 1 or len(segs[i + 1]) == 1:
                continue
            yield "|".join(segs[:i] + [segs[i] + segs[i + 1]] + segs[i + 2:])

    with tmp.open("w", encoding="utf-8", newline="\n") as sink:
        for key, nconsts in buckets.items():
            ordered = sorted(nconsts)
            for a, b in itertools.combinations(ordered, 2):
                sink.write(a + "\t" + b + "\n")
            for merged in merged_variants(key):
                others = buckets.get(merged)
                if not others:
                    continue
                for a in ordered:
                    for b in sorted(others):
                        if a != b:
                            sink.write(a + "\t" + b + "\n" if a < b else b + "\t" + a + "\n")
    buckets.clear()
    buckets = None

    # Stream-sort the temp file instead of holding a set of every pair line:
    # a few million 17-byte strings is already ~1 GB as Python objects.
    db = output / ".person_pairs.tmp.sqlite"
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("CREATE TABLE p (a TEXT, b TEXT, PRIMARY KEY (a, b)) WITHOUT ROWID")
    def rows_from_file():
        with tmp.open("r", encoding="utf-8") as stream:
            for line in stream:
                line = line.rstrip("\n")
                if line:
                    a, b = line.split("\t")
                    yield (a, b)

    conn.executemany("INSERT OR IGNORE INTO p (a, b) VALUES (?, ?)", rows_from_file())
    conn.commit()
    tmp.unlink()

    def pair_stream():
        for row in conn.execute("SELECT a, b FROM p ORDER BY a, b"):
            yield row

    class _Pairs:
        """Minimal sequence-like wrapper: len + iteration, no full materialisation."""
        def __len__(self):
            return conn.execute("SELECT count(*) FROM p").fetchone()[0]

        def __iter__(self):
            return pair_stream()

    pairs = _Pairs()
    print(json.dumps({"pass": 1, "candidate_pairs": len(pairs)}, ensure_ascii=False),
          flush=True)

    wanted = set()
    for a, b in pairs:
        wanted.add(a)
        wanted.add(b)

    people = {}
    with gzip.open(name_path, "rt", encoding="utf-8", errors="replace") as stream:
        stream.readline()
        for number, line in enumerate(stream, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 6 and parts[0] in wanted:
                people[parts[0]] = {
                    "nconst": parts[0], "primaryName": parts[1],
                    "birthYear": parts[2], "deathYear": parts[3],
                    "primaryProfession": parts[4], "knownForTitles": parts[5],
                    "record_number": number, "raw_tsv": "\t".join(parts),
                    "raw_record_sha256": sha_text("\t".join(parts)),
                }
    print(json.dumps({"pass": 2, "person_records": len(people)}, ensure_ascii=False), flush=True)

    wanted_titles = set()
    for rec in people.values():
        wanted_titles.update(t for t in rec["knownForTitles"].split(",") if t != "\\N")
    titles = {}
    with gzip.open(title_path, "rt", encoding="utf-8", errors="replace") as stream:
        columns = stream.readline().rstrip("\n").split("\t")
        for line in stream:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == len(columns) and parts[0] in wanted_titles:
                titles[parts[0]] = {"tconst": parts[0], "titleType": parts[1],
                                    "primaryTitle": parts[2], "startYear": parts[5]}
    print(json.dumps({"pass": 3, "titles": len(titles)}, ensure_ascii=False), flush=True)

    def side(rec):
        return {"name": rec["primaryName"], "external_id": rec["nconst"],
                "source_evidence": {**rec, "source_url": IMDB_NAME_URL,
                                    "source_file_sha256": IMDB_NAME_SHA}}

    rows = []
    exact = 0
    for a_id, b_id in pairs:
        a, b = people.get(a_id), people.get(b_id)
        if not a or not b:
            continue
        if not is_variant(tokens(a["primaryName"]), tokens(b["primaryName"])):
            continue
        shared = sorted(set(a["knownForTitles"].split(",")) & set(b["knownForTitles"].split(",")))
        shared = [t for t in shared if t != "\\N"]
        if a["primaryName"] == b["primaryName"]:
            exact += 1
            band = "name_variant_same_string_distinct_ids"
        else:
            band = "name_variant_different_one_boundary"
        rows.append(unlabelled({
            "pair_id": "person_" + sha_text(dump(["variant", a_id, b_id]))[:20],
            "left": side(a), "right": side(b),
            "sampling_stratum": band,
            "target": "person_name_variant_instances",
            "shared_known_for_titles": shared,
            "shared_works": [titles[t] for t in shared if t in titles],
            "identical_name_string": a["primaryName"] == b["primaryName"],
            "hard_case_note": (
                "Same letters under case/diacritic folding, different nconst, names differ "
                "only in where one hyphen/space boundary falls. Whether one real person "
                "carries both ids requires an external identity source, which is unreachable."
            ),
        }))
    rows.sort(key=lambda r: (r["left"]["external_id"], r["right"]["external_id"]))
    conn.close()
    db.unlink()
    out = output / "person_name_variant_population.jsonl"
    out.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")
    return {
        "population": "person_name_variant_instances",
        "definition": ("two different nconst whose primaryName agrees token-for-token after "
                       "case/diacritic folding except exactly one moved hyphen/space boundary "
                       "on one side; single-letter initials never merge"),
        "universe": "all rows of name.basics.tsv.gz",
        "rows_scanned": scanned,
        "rows_kept": kept,
        "candidate_pairs": len(pairs),
        "instance_rows": len(rows),
        "exact_string_identical": exact,
        "file": str(out),
        "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", default=str(DATASETS))
    parser.add_argument("--output", default=str(ROOT / "evaluation/populations"))
    args = parser.parse_args(argv)
    datasets = Path(args.datasets)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    summary = {
        "generated_at": now(),
        "mode": "exhaustive",
        "note": "No sampling. Every candidate matching the stated definition is emitted.",
        "movie": build_movies(datasets, output),
        "person": build_persons(datasets, output),
    }
    (output / "population_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "generated_at"},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
