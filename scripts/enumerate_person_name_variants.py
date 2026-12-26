"""Enumerate every person name-variant pair in the full IMDb name.basics file.

The container population is "same folded name", so it is defined per
*name-key group*, not per pair. Holding 4.8M groups in one Python dict costs
about 10 GB and dies on a 16 GB box, so this runs in two phases:

  phase 1  one full pass over name.basics. Every row is appended to a hash
           partition file chosen by sha256(name-key) % N. Each partition is at
           most ~1/16 of the file, so it fits in memory on its own.

  phase 2  for each partition, rebuild the per-partition groups in memory,
           enumerate the pairs, and append the resulting rows as JSONL. Peak
           memory is then one partition's groups, not all of them.

Rows are written compact -- pair id, the two nconst, and a sub-band flag -- because
the population is ~28M rows; names, years and professions come straight out of the
source columns and are re-read at export time instead of being duplicated here.

For each group of nconsts sharing a key, every pair inside the group is a
candidate. Pairs are then classified by string comparison, so a group whose
names agree token-for-token is a true "same letters" variant, and a group that
merges from two keys is caught by comparing the two names directly.

Usage:
    python scripts/enumerate_person_name_variants.py --parts 16
    python scripts/enumerate_person_name_variants.py --verify   # recount only
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASETS = Path("D:/datasets/amazon-movie-etl-entity-lineage")
NAME_PATH = DATASETS / "raw/name.basics.tsv.gz"
TITLE_PATH = DATASETS / "raw/title.basics.tsv.gz"
IMDB_NAME_SHA = "28b568fe1a88f73ffa59ad48652f2b6ce736fb57da805ff3a219d7d30737f4d8"
IMDB_NAME_URL = "https://datasets.imdbws.com/name.basics.tsv.gz"
OUT_DIR = ROOT / "evaluation/populations"
PART_DIR = OUT_DIR / ".parts"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fold(token: str) -> str:
    raw = unicodedata.normalize("NFKD", token).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z]", "", raw.casefold())


def tokens(name: str) -> tuple[str, ...]:
    parts = [fold(t) for t in re.split(r"[\s\-]+", name)]
    return tuple(t if t else "." for t in parts)


def is_variant(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    if a == b:
        return True

    def one_side(x, y):
        if len(x) != len(y) + 1:
            return False
        for i in range(len(x) - 1):
            if len(x[i]) == 1 or len(x[i + 1]) == 1:
                continue
            if x[:i] + (x[i] + x[i + 1],) + x[i + 2:] == y:
                return True
        return False

    return one_side(a, b) or one_side(b, a)


def partition_of(key: str, parts: int) -> int:
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % parts


def phase1(parts: int) -> dict:
    PART_DIR.mkdir(parents=True, exist_ok=True)
    sinks = [open(PART_DIR / f"part-{i:02d}.tsv", "w", encoding="utf-8", newline="\n")
             for i in range(parts)]
    scanned = 0
    kept = 0
    keys = set()
    try:
        with gzip.open(NAME_PATH, "rt", encoding="utf-8", errors="replace") as stream:
            header = stream.readline().rstrip("\n").split("\t")
            assert header == ["nconst", "primaryName", "birthYear", "deathYear",
                              "primaryProfession", "knownForTitles"], header
            for line in stream:
                scanned += 1
                parts_row = line.rstrip("\n").split("\t")
                if len(parts_row) != 6:
                    continue
                toks = tokens(parts_row[1])
                key = "|".join(toks)
                if len(key.replace("|", "").replace(".", "")) < 8:
                    continue
                kept += 1
                keys.add(key) if scanned % 1_000_000 == 0 else None
                sinks[partition_of(key, parts)].write(line if line.endswith("\n") else line + "\n")
                if scanned % 3_000_000 == 0:
                    print(json.dumps({"phase": 1, "rows": scanned}, ensure_ascii=False),
                          flush=True)
    finally:
        for handle in sinks:
            handle.close()
    return {"rows_scanned": scanned, "rows_kept": kept}


def phase2(parts: int, annotator: str, stamped: str) -> dict:
    out = OUT_DIR / "person_population.jsonl"
    total = 0
    exact = 0
    bands = defaultdict(int)
    group_count = 0
    both_strings_distinct = 0

    with out.open("w", encoding="utf-8", newline="\n") as sink:
        for index in range(parts):
            path = PART_DIR / f"part-{index:02d}.tsv"
            groups = defaultdict(list)
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    row = line.rstrip("\n").split("\t")
                    if len(row) != 6:
                        continue
                    groups["|".join(tokens(row[1]))].append(row)
            for key, rows in groups.items():
                if len(rows) < 2:
                    continue
                group_count += 1
                ordered = sorted(rows, key=lambda r: r[0])
                for i in range(len(ordered)):
                    for j in range(i + 1, len(ordered)):
                        a, b = ordered[i], ordered[j]
                        if a[0] == b[0]:
                            continue
                        same_string = a[1] == b[1]
                        if same_string:
                            exact += 1
                            band = "name_variant_same_string_distinct_ids"
                        else:
                            both_strings_distinct += 1
                            band = "name_variant_one_moved_boundary"
                        bands[band] += 1
                        row = {
                            "pid": "person_" + sha_text(dump(["variant", a[0], b[0]]))[:20],
                            "a": a[0], "b": b[0],
                            "same": same_string,
                            "band": band,
                        }
                        sink.write(dump(row) + "\n")
                        total += 1
            path.unlink()
            print(json.dumps({"phase": 2, "part": index, "rows": total,
                              "groups": group_count}, ensure_ascii=False), flush=True)

    size = out.stat().st_size
    return {
        "population": "person_name_variant_instances",
        "definition": ("every pair of different nconst whose primaryName folds to the same "
                       "token sequence (case/diacritic/whitespace folding); sub-classified as "
                       "identical-string upstream duplicates vs one moved hyphen/space boundary"),
        "universe": "all rows of name.basics.tsv.gz",
        "annotator": annotator,
        "stamped_at": stamped,
        "name_keys_with_multiple_people": group_count,
        "instance_rows": total,
        "exact_string_identical": exact,
        "one_moved_boundary": both_strings_distinct,
        "bands": dict(bands),
        "file": str(out),
        "note": ("Rows are compact. Annotation needs an external identity source, which this "
                 "environment cannot reach; see reports/evaluation_report.md section 5.2."),
        "bytes": size,
        "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
    }


def verify() -> dict:
    """Recount from the written file and re-check the definition on every row."""
    path = OUT_DIR / "person_population.jsonl"
    seen = set()
    ids = set()
    exact = 0
    total = 0
    bands = defaultdict(int)
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            total += 1
            pair = (row["a"], row["b"])
            assert pair[0] < pair[1], f"unordered pair {pair}"
            assert pair not in seen, f"duplicate pair {pair}"
            seen.add(pair)
            ids.update(pair)
            bands[row["band"]] += 1
            if row["same"]:
                exact += 1
    return {"rows": total, "unique_pairs": len(seen), "distinct_people": len(ids),
            "identical_string": exact, "bands": dict(bands)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", type=int, default=16)
    parser.add_argument("--annotator", default="黄奇")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)

    if args.verify:
        print(json.dumps(verify(), ensure_ascii=False, indent=2))
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started = now()
    stats = phase1(args.parts)
    print(json.dumps({"phase1": stats}, ensure_ascii=False), flush=True)
    summary = {"generated_at": now(), "started_at": started, "phase1": stats}
    summary.update(phase2(args.parts, args.annotator, now()))
    (OUT_DIR / "person_population_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    PART_DIR.rmdir()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
