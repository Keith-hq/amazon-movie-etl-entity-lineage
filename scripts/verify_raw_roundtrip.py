"""Independently compare deterministic warehouse samples with source bytes."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import random
import sqlite3
from urllib.parse import quote

FIELDS = (
    (b"product/productId", "product_id"), (b"review/userId", "reviewer_id"),
    (b"review/profileName", "profile_name"), (b"review/helpfulness", "helpfulness_raw"),
    (b"review/score", "score_raw"), (b"review/time", "review_time_raw"),
    (b"review/summary", "summary"), (b"review/text", "review_text"),
)
DEDUP_RULE = "exact-all-eight-raw-fields-v1"


def raw_values(raw: bytes) -> list[bytes]:
    """Read ordered field delimiters independently of the production parser."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    values = []
    remaining = raw
    for index, (prefix, _) in enumerate(FIELDS):
        marker = prefix + b":"
        if not remaining.startswith(marker):
            raise ValueError("Missing expected original field: " + prefix.decode())
        remaining = remaining[len(marker):]
        if remaining.startswith(b" "):
            remaining = remaining[1:]
        if index + 1 < len(FIELDS):
            value, separator, remaining = remaining.partition(b"\n" + FIELDS[index + 1][0] + b":")
            if not separator:
                raise ValueError("Missing next original field delimiter")
            if value.endswith(b"\r"):
                value = value[:-1]
            remaining = FIELDS[index + 1][0] + b":" + remaining
        else:
            value = remaining[:-1] if remaining.endswith(b"\n") else remaining
            if remaining.endswith(b"\r\n"):
                value = value[:-1]
        values.append(value.replace(b"\r\n", b"\n"))
    return values


def compare(raw: bytes, row: sqlite3.Row) -> list[str]:
    failures = []
    values = raw_values(raw)
    for (_, column), value in zip(FIELDS, values):
        if value.decode(row["source_encoding"], errors="strict") != row[column]:
            failures.append(column)
    source_id = hashlib.sha256(f'{row["file_id"]}:{row["record_number"]}'.encode("ascii")).hexdigest()
    if source_id != row["source_review_id"]:
        failures.append("source_review_id")
    digest = hashlib.sha256()
    digest.update((DEDUP_RULE + "\0").encode("ascii"))
    for value in values:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    if digest.hexdigest() != row["logical_review_id"]:
        failures.append("logical_review_id")
    return failures


def verify(db_path: Path, sample_size: int = 1000) -> dict:
    if sample_size <= 0:
        raise ValueError("Sample size must be positive")
    uri = "file:" + quote(Path(db_path).resolve().as_posix(), safe="/:") + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    try:
        sources = db.execute("SELECT * FROM source_file").fetchall()
        if len(sources) != 1 or sources[0]["status"] != "complete" or not sources[0]["gzip_verified"]:
            raise ValueError("A complete single-source warehouse is required")
        source = sources[0]
        if source["file_id"] != source["sha256"]:
            raise ValueError("Source file identity must equal its compressed SHA-256")
        if source["encoding"] not in ("utf-8", "latin-1"):
            raise ValueError("Unsupported source encoding")
        count = source["record_count"]
        if count < 1:
            raise ValueError("No source records")
        seed = source["sha256"]
        numbers = set(random.Random(seed).sample(range(1, count + 1), min(sample_size, count)))
        numbers.update((1, count))
        rows = []
        for number in sorted(numbers):
            row = db.execute("SELECT * FROM review WHERE file_id=? AND record_number=?", (source["file_id"], number)).fetchone()
            if row is None:
                raise ValueError(f"Sampled source record {number} is missing or quarantined")
            if not (isinstance(row["raw_start_offset"], int) and isinstance(row["raw_end_offset"], int)
                    and 0 <= row["raw_start_offset"] < row["raw_end_offset"]):
                raise ValueError(f"Invalid source locator for sampled record {number}")
            rows.append(row)
    finally:
        db.close()
    source_path = Path(source["path"])
    stat_before = source_path.stat()
    with source_path.open("rb") as stream:
        compressed_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    if compressed_hash != source["sha256"]:
        raise ValueError("Compressed source changed")
    errors, sampled = [], []
    with gzip.open(source_path, "rb") as stream:
        offset = 0
        line_number = 1
        for row in sorted(rows, key=lambda item: item["raw_start_offset"]):
            wanted = row["raw_start_offset"]
            if wanted < offset:
                raise ValueError("Sampled source locators overlap")
            while offset < wanted:
                chunk = stream.read(min(4 * 1024 * 1024, wanted - offset))
                if not chunk:
                    raise ValueError("Unexpected source EOF before a sampled record")
                offset += len(chunk)
                line_number += chunk.count(b"\n")
            length = row["raw_end_offset"] - wanted
            raw = stream.read(length)
            if len(raw) != length:
                raise ValueError("Unexpected source EOF inside a sampled record")
            offset += len(raw)
            mismatches = compare(raw, row)
            if row["source_encoding"] != source["encoding"]:
                mismatches.append("source_encoding")
            start_line = line_number
            end_line = start_line + raw.count(b"\n") - int(raw.endswith(b"\n"))
            if row["raw_start_line"] != start_line:
                mismatches.append("raw_start_line")
            if row["raw_end_line"] != end_line:
                mismatches.append("raw_end_line")
            line_number += raw.count(b"\n")
            if mismatches:
                errors.append({"record_number": row["record_number"], "mismatched_fields": mismatches})
            sampled.append({"record_number": row["record_number"], "raw_start_offset": wanted,
                            "raw_end_offset": row["raw_end_offset"], "raw_start_line": start_line,
                            "raw_end_line": end_line, "raw_sha256": hashlib.sha256(raw).hexdigest()})
        # Consume EOF to verify the gzip footer even when the final locator
        # excludes trailing record separators.
        while chunk := stream.read(4 * 1024 * 1024):
            offset += len(chunk)
        if offset != source["uncompressed_bytes"]:
            raise ValueError("Source uncompressed byte count differs from warehouse metadata")
    stat_after = source_path.stat()
    if (stat_before.st_size, stat_before.st_mtime_ns) != (stat_after.st_size, stat_after.st_mtime_ns):
        raise ValueError("Source changed during readback")
    return {"passed": not errors, "scope": "Deterministic raw field/ID/locator sample, not a population error-rate estimate",
            "db": str(Path(db_path).resolve()), "source_sha256": compressed_hash,
            "source_record_count": count, "seed": seed, "sample_count": len(rows),
            "method": "SHA-seeded simple random record numbers plus first and last; independent ordered delimiter reader",
            "gzip_crc_verified": True, "dedup_rule": DEDUP_RULE,
            "checked_fields": [column for _, column in FIELDS] + ["source_review_id", "logical_review_id", "source_encoding", "raw_start_line", "raw_end_line", "raw_start_offset", "raw_end_offset"],
            "errors": errors, "sampled_records": sampled, "generated_at": datetime.now(timezone.utc).isoformat()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--sample-size", default=1000, type=int)
    args = parser.parse_args()
    result = verify(args.db, args.sample_size)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("passed", "sample_count", "errors")}, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 2)
