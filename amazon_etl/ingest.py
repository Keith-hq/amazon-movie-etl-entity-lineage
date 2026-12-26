"""Lossless, bounded-memory SNAP review ingestion (Python standard library only).

Source identity is the compressed file SHA-256. Records are framed by a blank
separator followed by ``product/productId:``. After ``review/text:`` every other
field-looking line is content. UTF-8 is validated over the *entire* decompressed
stream before choosing UTF-8 or reversible Latin-1; no replacement decoding is
permitted. Gzip CRC/length checks must pass before any file can be complete.
"""
from __future__ import annotations

import codecs
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from typing import BinaryIO, Iterator

PARSER_VERSION = "snap-stream-v1.0.1"
DEDUP_RULE = "exact-all-eight-raw-fields-v1"
SOURCE_URL = "https://snap.stanford.edu/data/movies.txt.gz"
FIELDS = (
    b"product/productId", b"review/userId", b"review/profileName",
    b"review/helpfulness", b"review/score", b"review/time",
    b"review/summary", b"review/text",
)
ASIN_RE = re.compile(r"[A-Z0-9]{10}\Z")
HELPFUL_RE = re.compile(r"([0-9]+)/([0-9]+)\Z")
INTEGER_RE = re.compile(r"-?[0-9]+\Z")
SQLITE_MAX_INT = (1 << 63) - 1
MAX_BATCH_RAW_BYTES = 32 * 1024 * 1024


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open the warehouse with FK enforcement and durable, WAL transactions."""
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), timeout=60)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute("PRAGMA busy_timeout = 60000")
    connection.execute("PRAGMA cache_size = -65536")
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    schema = Path(__file__).resolve().parent.parent / "sql" / "raw_schema.sql"
    connection.executescript(schema.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_encoding(path: Path) -> tuple[str, str, int]:
    """Validate gzip EOF/CRC and all UTF-8 bytes; otherwise explicitly use Latin-1."""
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    utf8_valid = True
    failure = None
    offset = 0
    with gzip.open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            if utf8_valid:
                buffered = len(decoder.getstate()[0])
                try:
                    decoder.decode(chunk, final=False)
                except UnicodeDecodeError as exc:
                    utf8_valid = False
                    failure = offset - buffered + exc.start
            offset += len(chunk)
        if utf8_valid:
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError as exc:
                utf8_valid = False
                failure = offset - len(decoder.getstate()[0]) + exc.start
    if utf8_valid:
        return "utf-8", "Entire gzip stream passes strict UTF-8 validation; no replacement decoding.", offset
    return ("latin-1", f"Strict UTF-8 fails at decompressed byte {failure}; Latin-1 is a reversible "
            "byte-to-codepoint mapping. Original compressed bytes remain authoritative; no bytes discarded.", offset)


@dataclass(frozen=True)
class RawRecord:
    number: int
    start_line: int
    end_line: int
    start_offset: int
    end_offset: int
    raw: bytes


def iter_records(stream: BinaryIO) -> Iterator[RawRecord]:
    """Frame records without reinterpreting field prefixes inside review bodies.

    Whitespace-only content is not a separator. Only physically empty lines are
    separator candidates, and only a following product header confirms a new
    record. Unconfirmed empty lines inside a body are preserved byte-for-byte.
    """
    lines: list[bytes] = []
    pending: list[bytes] = []
    start_line = start_offset = end_line = end_offset = 0
    offset = number = 0
    for line_number, line in enumerate(stream, 1):
        line_start_offset = offset
        offset += len(line)
        if line_number == 1 and line.startswith(codecs.BOM_UTF8):
            # BOM is retained in raw evidence and removed only by parse_record.
            first_content = line[len(codecs.BOM_UTF8):]
        else:
            first_content = line
        if first_content in (b"\n", b"\r\n"):
            if lines:
                pending.append(line)
            continue
        if lines and pending and first_content.startswith(b"product/productId:"):
            number += 1
            yield RawRecord(number, start_line, end_line, start_offset, end_offset, b"".join(lines))
            lines = []
            pending = []
        if not lines:
            start_line = line_number
            start_offset = line_start_offset
        elif pending:
            lines.extend(pending)
            pending = []
        lines.append(line)
        end_line = line_number
        end_offset = offset
    if lines:
        number += 1
        yield RawRecord(number, start_line, end_line, start_offset, end_offset, b"".join(lines))


def _without_eol(line: bytes) -> bytes:
    if line.endswith(b"\n"):
        line = line[:-1]
        if line.endswith(b"\r"):
            line = line[:-1]
    return line


def parse_record(raw: bytes) -> tuple[list[bytes], list[str]]:
    """Extract the eight fields, preserving body/summary continuation lines."""
    lines = raw.splitlines(keepends=True)
    if lines and lines[0].startswith(codecs.BOM_UTF8):
        lines[0] = lines[0][len(codecs.BOM_UTF8):]
    values: list[bytes] = []
    reasons: list[str] = []
    current = -1
    for source_line in lines:
        line = _without_eol(source_line)
        if current == 7:
            values[7] += b"\n" + line
            continue
        # Only the expected next field opens a new field. Prefixes embedded in
        # a value are not split and the terminal text body is never re-parsed.
        expected = FIELDS[current + 1] + b":"
        if line.startswith(expected):
            value = line[len(expected):]
            if value.startswith(b" "):
                value = value[1:]
            values.append(value)
            current += 1
            continue
        observed = next((i for i, field in enumerate(FIELDS) if line.startswith(field + b":")), None)
        if current == 6:
            # A summary can span lines. review/text is the only next delimiter.
            values[6] += b"\n" + line
        elif current == 2 and observed is None:
            # SNAP profile names are opaque display strings and a small number
            # contain embedded newlines. A known field prefix remains an error
            # here, preserving strict field-boundary checks.
            values[2] += b"\n" + line
        elif observed is not None:
            if observed <= current:
                reasons.append(f"duplicate_field:{FIELDS[observed].decode('ascii')}")
            else:
                reasons.append(f"out_of_order_field:{FIELDS[observed].decode('ascii')};expected:{expected.decode('ascii')}")
        else:
            reasons.append(f"unexpected_continuation_before_text:field_index={current}")
    if len(values) != 8:
        reasons.append("missing_fields:" + ",".join(field.decode("ascii") for field in FIELDS[len(values):]))
    return values, reasons


def _source_id(file_id: str, number: int) -> str:
    return hashlib.sha256(f"{file_id}:{number}".encode("ascii")).hexdigest()


def _logical_id(values: list[bytes]) -> str:
    digest = hashlib.sha256()
    digest.update((DEDUP_RULE + "\0").encode("ascii"))
    for value in values:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


def normalize(values: list[bytes], encoding: str) -> tuple[dict, list[str], list[tuple[str, str, str, str]]]:
    decoded = [value.decode(encoding, errors="strict") for value in values]
    product, reviewer, profile, helpfulness, score_raw, epoch_raw, summary, body = decoded
    fatal: list[str] = []
    issues: list[tuple[str, str, str, str]] = []
    if ASIN_RE.fullmatch(product) is None:
        fatal.append("invalid_product_id:expected_10_uppercase_alphanumeric_characters")
    # SNAP deliberately uses the non-Amazon sentinel `unknown`; retain it as a
    # source user key and report it, rather than inventing or dropping users.
    if not reviewer or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in reviewer):
        fatal.append("invalid_reviewer_id:empty_control_or_whitespace")
    elif reviewer.lower() == "unknown":
        issues.append(("reviewer_id", reviewer, "unknown_reviewer", "Source supplies an unknown reviewer sentinel; retained as source key."))
    try:
        score = float(score_raw)
        if not math.isfinite(score) or not 1 <= score <= 5:
            raise ValueError
    except ValueError:
        score = None
        fatal.append("invalid_score:expected_finite_value_between_1_and_5")
    match = HELPFUL_RE.fullmatch(helpfulness)
    helpful = total = None
    if match:
        try:
            numerator, denominator = (int(value) for value in match.groups())
            if numerator <= denominator <= SQLITE_MAX_INT:
                helpful, total = numerator, denominator
        except ValueError:
            # Python's integer digit safety limit can reject maliciously large
            # counts; preserve the field as an issue instead of aborting ETL.
            pass
    if helpful is None:
        issues.append(("helpfulness", helpfulness, "invalid_helpfulness", "Expected nonnegative integer numerator/denominator with numerator <= denominator; normalized votes set NULL."))
    epoch = epoch_utc = None
    if INTEGER_RE.fullmatch(epoch_raw):
        try:
            candidate = int(epoch_raw)
            if not -SQLITE_MAX_INT <= candidate <= SQLITE_MAX_INT:
                raise ValueError
            candidate_utc = datetime.fromtimestamp(candidate, timezone.utc).isoformat(timespec="seconds")
            epoch, epoch_utc = candidate, candidate_utc
        except (OverflowError, OSError, ValueError):
            pass
    if epoch is None:
        issues.append(("review_time", epoch_raw, "invalid_review_time", "Invalid Unix seconds or outside datetime supported range; raw value retained, UTC set NULL."))
    for name, value in (("profile_name", profile), ("summary", summary), ("review_text", body)):
        if not value:
            issues.append((name, value, "empty_field", "Present but empty source field retained without imputation."))
    return dict(product_id=product, reviewer_id=reviewer, profile_name=profile,
                helpfulness_raw=helpfulness, helpful_votes=helpful, total_votes=total,
                score=score, review_time=epoch, review_time_utc=epoch_utc,
                summary=summary, review_text=body, score_raw=score_raw, review_time_raw=epoch_raw), fatal, issues


REVIEW_INSERT = """INSERT INTO review
(source_review_id,file_id,record_number,product_id,reviewer_id,profile_name,
helpfulness_raw,helpful_votes,total_votes,score,review_time,review_time_utc,summary,
review_text,logical_review_id,raw_start_line,raw_end_line,raw_start_offset,
raw_end_offset,source_encoding,score_raw,review_time_raw,run_id)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""


def _write_batch(connection: sqlite3.Connection, records: list[RawRecord], *, file_id: str,
                 encoding: str, run_id: str, checkpoint: dict) -> dict:
    products: set[str] = set()
    reviewers: set[str] = set()
    reviews = []
    logical = {}
    mappings = []
    quarantines = []
    issue_rows = []
    next_checkpoint = dict(checkpoint)
    for record in records:
        source_id = _source_id(file_id, record.number)
        values, errors = parse_record(record.raw)
        if not errors:
            normalized, errors, issues = normalize(values, encoding)
        if errors:
            quarantines.append((source_id, file_id, record.number, record.start_line, record.end_line,
                                record.start_offset, record.end_offset, json.dumps(errors, ensure_ascii=False),
                                record.raw, run_id))
            continue
        n = normalized
        logical_id = _logical_id(values)
        products.add(n["product_id"])
        reviewers.add(n["reviewer_id"])
        logical.setdefault(logical_id, (logical_id, source_id, n["product_id"], DEDUP_RULE))
        reviews.append((source_id, file_id, record.number, n["product_id"], n["reviewer_id"], n["profile_name"],
                        n["helpfulness_raw"], n["helpful_votes"], n["total_votes"], n["score"],
                        n["review_time"], n["review_time_utc"], n["summary"], n["review_text"], logical_id,
                        record.start_line, record.end_line, record.start_offset, record.end_offset,
                        encoding, n["score_raw"], n["review_time_raw"], run_id))
        mappings.append((source_id, logical_id, DEDUP_RULE))
        for field, raw_value, code, reason in issues:
            issue_id = hashlib.sha256(f"{source_id}:{field}:{code}".encode("ascii")).hexdigest()
            issue_rows.append((issue_id, source_id, file_id, record.number, field, raw_value, code,
                               reason, PARSER_VERSION, run_id))
    with connection:
        connection.executemany("INSERT OR IGNORE INTO product(product_id) VALUES (?)", ((p,) for p in products))
        connection.executemany("INSERT OR IGNORE INTO reviewer(reviewer_id) VALUES (?)", ((r,) for r in reviewers))
        before_logical = connection.total_changes
        connection.executemany("INSERT OR IGNORE INTO logical_review VALUES (?,?,?,?)", logical.values())
        inserted_logical = connection.total_changes - before_logical
        connection.executemany(REVIEW_INSERT, reviews)
        connection.executemany("INSERT INTO review_mapping VALUES (?,?,?)", mappings)
        connection.executemany("INSERT INTO quarantine VALUES (?,?,?,?,?,?,?,?,?,?)", quarantines)
        connection.executemany("INSERT INTO quality_issue VALUES (?,?,?,?,?,?,?,?,?,?)", issue_rows)
        next_checkpoint.update(record_number=records[-1].number,
                               raw_end_line=records[-1].end_line,
                               raw_end_offset=records[-1].end_offset,
                               valid_count=checkpoint["valid_count"] + len(reviews),
                               quarantine_count=checkpoint["quarantine_count"] + len(quarantines),
                               duplicate_count=checkpoint["duplicate_count"] + len(reviews) - inserted_logical,
                               issue_count=checkpoint["issue_count"] + len(issue_rows))
        connection.execute("""UPDATE ingest_checkpoint SET record_number=:record_number,
            raw_end_line=:raw_end_line,raw_end_offset=:raw_end_offset,valid_count=:valid_count,
            quarantine_count=:quarantine_count,duplicate_count=:duplicate_count,issue_count=:issue_count,
            updated_at=:updated_at WHERE file_id=:file_id""",
            dict(next_checkpoint, file_id=file_id, updated_at=utc_now()))
        connection.execute("""UPDATE source_file SET record_count=?,valid_count=?,quarantine_count=? WHERE file_id=?""",
                           (next_checkpoint["record_number"], next_checkpoint["valid_count"], next_checkpoint["quarantine_count"], file_id))
        connection.execute("""UPDATE etl_run SET read_count=read_count+?,inserted_count=inserted_count+?,
            quarantined_count=quarantined_count+?,merged_count=merged_count+? WHERE run_id=?""",
            (len(records), len(reviews), len(quarantines), len(reviews) - inserted_logical, run_id))
    return next_checkpoint


@contextmanager
def ingest_lock(db_path: str | Path):
    """One importer per database, released by the OS even after forced exit.

    Keep the tiny sidecar permanently: removing a lock file can let a second
    process lock a different inode while the first still holds the original.
    """
    if str(db_path) == ":memory:":
        yield
        return
    lock_path = Path(str(Path(db_path).resolve()) + ".ingest.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another review importer already holds this database lock") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def ingest(source_path: str | Path, db_path: str | Path, *, batch_size: int = 10000,
           stop_after_batches: int | None = None) -> dict:
    with ingest_lock(db_path):
        return _ingest_locked(source_path, db_path, batch_size=batch_size,
                              stop_after_batches=stop_after_batches)


def _ingest_locked(source_path: str | Path, db_path: str | Path, *, batch_size: int = 10000,
           stop_after_batches: int | None = None) -> dict:
    """Import all records, or resume atomically after a committed batch.

    ``stop_after_batches`` is an intentional recovery-test hook. A stopped run
    returns status ``interrupted``; it never marks an incomplete file complete.
    Changed parser versions fail closed rather than silently reusing checkpoints.
    """
    if batch_size <= 0 or (stop_after_batches is not None and stop_after_batches <= 0):
        raise ValueError("batch_size and stop_after_batches must be positive")
    source_path = Path(source_path).resolve()
    original_stat = source_path.stat()
    file_id = sha256_file(source_path)
    connection = connect(db_path)
    # A bounded 256 MiB page cache reduces repeated index I/O on the full corpus.
    # Durability remains WAL + synchronous=FULL; no constraint is disabled.
    connection.execute("PRAGMA cache_size = -262144")
    initialize(connection)
    run_id = str(uuid.uuid4())
    started = time.monotonic()
    try:
        with connection:
            connection.execute("""INSERT OR IGNORE INTO source_file
                (file_id,sha256,path,url,bytes,acquired_at,parser_version) VALUES (?,?,?,?,?,?,?)""",
                (file_id, file_id, str(source_path), SOURCE_URL, original_stat.st_size, utc_now(), PARSER_VERSION))
            source = connection.execute("SELECT * FROM source_file WHERE file_id=?", (file_id,)).fetchone()
            if source["parser_version"] != PARSER_VERSION:
                raise ValueError("Parser version differs from registered file; explicit versioned rebuild required")
            connection.execute("""UPDATE etl_run SET status='interrupted',ended_at=?,
                error='Previous process exited before closing its run; recovered under the exclusive ingestion lock.'
                WHERE task='review_ingest' AND status='running'""", (utc_now(),))
            connection.execute("INSERT INTO etl_run(run_id,task,file_id,started_at,status,parser_version) VALUES (?,?,?,?,?,?)",
                               (run_id, "review_ingest", file_id, utc_now(), "running", PARSER_VERSION))
            connection.execute("""INSERT OR IGNORE INTO ingest_checkpoint
                (file_id,updated_at,parser_version) VALUES (?,?,?)""", (file_id, utc_now(), PARSER_VERSION))
        if source["status"] == "complete":
            with connection:
                connection.execute("UPDATE etl_run SET status='noop',ended_at=? WHERE run_id=?", (utc_now(), run_id))
            return _result(connection, file_id, run_id, "noop", started)
        with connection:
            connection.execute("UPDATE source_file SET status='validating',error=NULL WHERE file_id=?", (file_id,))
        if not source["gzip_verified"]:
            print(f"[ingest] validating gzip CRC and full-file encoding: {source_path.name}", flush=True)
            encoding, decision, uncompressed = inspect_encoding(source_path)
            with connection:
                connection.execute("""UPDATE source_file SET encoding=?,encoding_decision=?,uncompressed_bytes=?,
                    gzip_verified=1 WHERE file_id=?""", (encoding, decision, uncompressed, file_id))
        else:
            encoding = source["encoding"]
        current_stat = source_path.stat()
        if (original_stat.st_size, original_stat.st_mtime_ns) != (current_stat.st_size, current_stat.st_mtime_ns):
            raise ValueError("Source file changed during validation")
        checkpoint = dict(connection.execute("SELECT * FROM ingest_checkpoint WHERE file_id=?", (file_id,)).fetchone())
        if checkpoint["parser_version"] != PARSER_VERSION:
            raise ValueError("Checkpoint parser version mismatch")
        resume_after = checkpoint["record_number"]
        with connection:
            connection.execute("UPDATE source_file SET status='ingesting' WHERE file_id=?", (file_id,))
        batches = 0
        pending: list[RawRecord] = []
        pending_bytes = 0
        seen = 0
        with gzip.open(source_path, "rb") as stream:
            for record in iter_records(stream):
                seen = record.number
                if record.number <= resume_after:
                    continue
                pending.append(record)
                pending_bytes += len(record.raw)
                if len(pending) == batch_size or pending_bytes >= MAX_BATCH_RAW_BYTES:
                    checkpoint = _write_batch(connection, pending, file_id=file_id, encoding=encoding,
                                              run_id=run_id, checkpoint=checkpoint)
                    pending = []
                    pending_bytes = 0
                    batches += 1
                    if batches == 1 or batches % 10 == 0:
                        print(f"[ingest] records={checkpoint['record_number']:,} valid={checkpoint['valid_count']:,} "
                              f"quarantine={checkpoint['quarantine_count']:,} duplicates={checkpoint['duplicate_count']:,} "
                              f"elapsed={time.monotonic()-started:.1f}s", flush=True)
                    if stop_after_batches is not None and batches >= stop_after_batches:
                        with connection:
                            connection.execute("UPDATE source_file SET status='interrupted' WHERE file_id=?", (file_id,))
                            connection.execute("UPDATE etl_run SET status='interrupted',ended_at=? WHERE run_id=?", (utc_now(), run_id))
                        return _result(connection, file_id, run_id, "interrupted", started)
        # Exiting gzip iteration is essential: it validates the footer and CRC.
        if pending:
            checkpoint = _write_batch(connection, pending, file_id=file_id, encoding=encoding,
                                      run_id=run_id, checkpoint=checkpoint)
        if seen != checkpoint["record_number"]:
            raise ValueError("EOF record count does not agree with durable checkpoint")
        if seen != checkpoint["valid_count"] + checkpoint["quarantine_count"]:
            raise ValueError("Read count does not equal valid plus quarantine count")
        final_stat = source_path.stat()
        if (original_stat.st_size, original_stat.st_mtime_ns) != (final_stat.st_size, final_stat.st_mtime_ns):
            raise ValueError("Source file changed during ingestion")
        with connection:
            connection.execute("UPDATE source_file SET status='complete',completed_at=?,error=NULL WHERE file_id=?", (utc_now(), file_id))
            connection.execute("UPDATE etl_run SET status='complete',ended_at=? WHERE run_id=?", (utc_now(), run_id))
        return _result(connection, file_id, run_id, "complete", started)
    except BaseException as exc:
        connection.rollback()
        status = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
        with connection:
            connection.execute("UPDATE source_file SET status=?,error=? WHERE file_id=?", (status, str(exc), file_id))
            connection.execute("UPDATE etl_run SET status=?,ended_at=?,error=? WHERE run_id=?", (status, utc_now(), str(exc), run_id))
        raise
    finally:
        connection.close()


def _result(connection: sqlite3.Connection, file_id: str, run_id: str, status: str, started: float) -> dict:
    checkpoint = dict(connection.execute("SELECT * FROM ingest_checkpoint WHERE file_id=?", (file_id,)).fetchone())
    source = connection.execute("SELECT encoding,gzip_verified FROM source_file WHERE file_id=?", (file_id,)).fetchone()
    run = connection.execute("SELECT * FROM etl_run WHERE run_id=?", (run_id,)).fetchone()
    return dict(file_id=file_id, run_id=run_id, status=status, record_count=checkpoint["record_number"],
                valid_count=checkpoint["valid_count"], quarantine_count=checkpoint["quarantine_count"],
                duplicate_count=checkpoint["duplicate_count"], issue_count=checkpoint["issue_count"],
                inserted_count=run["inserted_count"], encoding=source["encoding"],
                gzip_verified=bool(source["gzip_verified"]), elapsed_seconds=round(time.monotonic() - started, 3))
