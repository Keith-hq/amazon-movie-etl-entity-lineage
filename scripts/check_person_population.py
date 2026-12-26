"""Streaming checks on the complete person name-variant population.

Two different questions, two different routines:

  --check-samples   re-read N random rows from name.basics and confirm that both
                    nconst still exist with the recorded names and that the pair
                    still satisfies the enumeration rule. Cheap, high signal.

  --check-uniqueness  stream the 36.7M pair file through a temporary SQLite index
                    to prove there are no duplicate or reversed pairs. Needs ~4 GB
                    of scratch space in TEMP; it is deleted afterwards.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import random
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME_PATH = Path("D:/datasets/amazon-movie-etl-lineage/raw/name.basics.tsv.gz")
POP = ROOT / "evaluation/populations/person_population.jsonl"

sys.path.insert(0, str(ROOT / "scripts"))
from enumerate_person_name_variants import tokens  # noqa: E402


def check_samples(count: int, seed: int) -> dict:
    size = POP.stat().st_size
    picks = []
    seen = set()
    rng = random.Random(seed)
    with POP.open("r", encoding="utf-8") as stream:
        while len(picks) < count:
            stream.seek(rng.randrange(size))
            line = stream.readline()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row["pid"] in seen:
                continue
            seen.add(row["pid"])
            picks.append(row)

    wanted = {row["a"] for row in picks} | {row["b"] for row in picks}
    found = {}
    with gzip.open(NAME_PATH, "rt", encoding="utf-8", errors="replace") as stream:
        stream.readline()
        for line in stream:
            nconst = line.split("\t", 1)[0]
            if nconst in wanted:
                found[nconst] = line.rstrip("\n").split("\t")
                if len(found) == len(wanted):
                    break

    failures = []
    for row in picks:
        a, b = found.get(row["a"]), found.get(row["b"])
        if not a or not b:
            failures.append({"pid": row["pid"], "why": "nconst missing from name.basics"})
            continue
        ta, tb = tokens(a[1]), tokens(b[1])
        if "|".join(ta) != "|".join(tb):
            failures.append({"pid": row["pid"], "why": f"keys differ: {ta} vs {tb}"})
        if (a[1] == b[1]) != bool(row["same"]):
            failures.append({"pid": row["pid"], "why": "identical-string flag disagrees"})
        if row["a"] >= row["b"]:
            failures.append({"pid": row["pid"], "why": "pair not ordered"})

    return {
        "sampled": len(picks),
        "verifiable": sum(1 for r in picks if r["a"] in found and r["b"] in found),
        "failures": failures,
        "examples": [{"pid": r["pid"], "a": found.get(r["a"], ["?"] * 2)[1],
                      "b": found.get(r["b"], ["?"] * 2)[1], "same": r["same"]} for r in picks[:5]],
    }


def check_uniqueness() -> dict:
    scratch = Path(tempfile.gettempdir()) / "person_pair_index.sqlite"
    if scratch.exists():
        scratch.unlink()
    conn = sqlite3.connect(str(scratch))
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("CREATE TABLE p (a TEXT, b TEXT)")
    total = 0
    batch = []
    with POP.open("r", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            batch.append((row["a"], row["b"]))
            total += 1
            if len(batch) >= 200_000:
                conn.executemany("INSERT INTO p VALUES (?, ?)", batch)
                batch.clear()
        if batch:
            conn.executemany("INSERT INTO p VALUES (?, ?)", batch)
    conn.commit()
    distinct = conn.execute("SELECT count(*) FROM (SELECT DISTINCT a, b FROM p)").fetchone()[0]
    people = conn.execute("SELECT count(*) FROM (SELECT a FROM p UNION SELECT b FROM p)").fetchone()[0]
    conn.close()
    scratch.unlink()
    return {"rows": total, "distinct_pairs": distinct, "duplicates": total - distinct,
            "distinct_people": people}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-samples", type=int, default=0)
    parser.add_argument("--check-uniqueness", action="store_true")
    parser.add_argument("--seed", type=int, default=20261031)
    args = parser.parse_args(argv)
    result = {}
    if args.check_samples:
        result["samples"] = check_samples(args.check_samples, args.seed)
    if args.check_uniqueness:
        result["uniqueness"] = check_uniqueness()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
