"""Stream UCSD 2018 Amazon metadata as evidence, without inventing movie facts.

The 2018 metadata snapshot and the 1997--2012 SNAP reviews describe different
collection periods. An ASIN match links product evidence only; it does not prove
that a current product title, edition, or film identity held in the review year.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import gzip
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from .ingest import connect, initialize, sha256_file, utc_now

METADATA_URL = "https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/metaFiles2/meta_Movies_and_TV.json.gz"
RULE_VERSION = "ucsd-metadata-v1.0.0"
CLASSIFICATIONS = ("movie", "non_movie", "collection", "series", "concert_other", "uncertain")

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata_file (
    file_sha256 TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    url TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    acquired_at TEXT NOT NULL,
    acquired_at_basis TEXT NOT NULL,
    status TEXT NOT NULL,
    gzip_verified INTEGER NOT NULL DEFAULT 0,
    read_count INTEGER NOT NULL DEFAULT 0,
    matched_count INTEGER NOT NULL DEFAULT 0,
    unmatched_count INTEGER NOT NULL DEFAULT 0,
    invalid_count INTEGER NOT NULL DEFAULT 0,
    rule_version TEXT NOT NULL,
    completed_at TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS metadata_product (
    source_id TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL REFERENCES metadata_file(file_sha256),
    line_number INTEGER NOT NULL,
    raw_start_offset INTEGER NOT NULL,
    raw_end_offset INTEGER NOT NULL,
    product_id TEXT NOT NULL REFERENCES product(product_id),
    snapshot_sha256 TEXT NOT NULL,
    raw_bytes BLOB NOT NULL,
    raw_json TEXT NOT NULL,
    title TEXT,
    classification TEXT NOT NULL,
    classification_evidence TEXT NOT NULL,
    normalized_json TEXT NOT NULL,
    UNIQUE(file_sha256,line_number)
);
CREATE INDEX IF NOT EXISTS ix_metadata_product_asin ON metadata_product(product_id);
CREATE TABLE IF NOT EXISTS metadata_feed_member (
    file_sha256 TEXT NOT NULL REFERENCES metadata_file(file_sha256),
    source_id TEXT NOT NULL,
    raw_evidence_id TEXT NOT NULL REFERENCES metadata_product(source_id),
    product_id TEXT NOT NULL REFERENCES product(product_id),
    occurrence INTEGER NOT NULL,
    PRIMARY KEY(file_sha256, source_id)
);
CREATE INDEX IF NOT EXISTS ix_metadata_feed_source ON metadata_feed_member(source_id,file_sha256);
CREATE TABLE IF NOT EXISTS metadata_quarantine (
    source_id TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL REFERENCES metadata_file(file_sha256),
    line_number INTEGER NOT NULL,
    raw_start_offset INTEGER NOT NULL,
    raw_end_offset INTEGER NOT NULL,
    raw_bytes BLOB NOT NULL,
    reason TEXT NOT NULL
);
"""


def _clean(value) -> str:
    return html.unescape(str(value)).strip()


def _values(value) -> list[str]:
    if isinstance(value, list):
        return [_clean(item) for item in value if isinstance(item, (str, int, float)) and _clean(item)]
    if isinstance(value, str) and value.strip():
        # UCSD structured credit lists occasionally use a single comma-delimited
        # string. Split only explicit list separators, never title text.
        return [part.strip() for part in re.split(r"\s*[;|]\s*", _clean(value)) if part.strip()]
    return []


def _details(raw: dict) -> dict:
    value = raw.get("details", {})
    return value if isinstance(value, dict) else {}


def _lookup(details: dict, *keys: str):
    for name, value in details.items():
        key = re.sub(r"[^a-z0-9]", "", html.unescape(str(name)).casefold())
        if key in keys:
            return value
    return None


def classify(raw: dict) -> tuple[str, dict]:
    """Conservative versioned product classification using explicit evidence."""
    title = _clean(raw.get("title", ""))
    categories = raw.get("category", [])
    flattened: list[str] = []
    def flatten(value):
        if isinstance(value, list):
            for child in value:
                flatten(child)
        elif isinstance(value, str):
            flattened.append(_clean(value))
    flatten(categories)
    category_text = " | ".join(flattened).casefold()
    title_text = title.casefold()
    details = _details(raw)
    evidence = {"rule_version": RULE_VERSION, "category": categories, "title": title,
                "details_keys": list(details), "basis": "No decisive work-type evidence; DVD/Blu-ray is a carrier, not proof of a movie."}
    if any(re.search(pattern, title_text) for pattern in (
        r"\b(?:complete|entire)\s+(?:series|season)\b", r"\bseason\s+(?:\d+|one|two|three|four|five)\b",
        r"\b(?:season|series)\s*:\s*\d+", r"\bepisodes?\s+\d+\b")) or "tv shows" in category_text or "television series" in category_text:
        evidence["basis"] = "Explicit television/season/episode wording or television category."
        return "series", evidence
    if any(re.search(pattern, title_text) for pattern in (
        r"\b\d+\s*[- ]?\s*(?:movie|film)\s+(?:collection|pack|set)\b",
        r"\b(?:trilogy|quadrilogy|movie collection|film collection|double feature|triple feature)\b")):
        evidence["basis"] = "Explicit multiple-film collection wording; component works are not inferred."
        return "collection", evidence
    if "concert" in category_text or re.search(r"\b(?:live in concert|concert film|concert collection)\b", title_text):
        evidence["basis"] = "Explicit concert category or concert wording."
        return "concert_other", evidence
    if any(term in category_text for term in ("video games", "software", "blank media", "accessories")):
        evidence["basis"] = "Explicit non-film product category."
        return "non_movie", evidence
    directors = _values(_lookup(details, "director", "directors"))
    work_type = _clean(_lookup(details, "worktype", "contenttype", "programtype") or "").casefold()
    # Even an explicit movie shelf contains instructional/religious videos. A
    # second structured film-specific signal is required for movie assignment.
    if work_type in ("feature film", "motion picture", "movie") or (
        any(category.casefold() == "movies" for category in flattened) and directors
    ):
        evidence["basis"] = "Explicit structured feature-film type, or Movies category plus structured director credits."
        return "movie", evidence
    return "uncertain", evidence


def normalize_metadata(raw: dict, *, source_id: str, file_sha256: str, line: int,
                       rawline: bytes, acquired_at: str, occurrence: int = 1,
                       raw_start_offset: int | None = None, raw_end_offset: int | None = None) -> dict:
    details = _details(raw)
    classification, evidence = classify(raw)
    edition = {}
    for output, keys in {
        "format": ("format", "mediaformat"), "language": ("language", "languages"),
        "subtitles": ("subtitles",), "region": ("region", "regioncode"),
        "runtime": ("runtime", "runningtime"), "studio": ("studio", "distributor"),
        "number_of_discs": ("numberofdiscs",), "product_release_date": ("dvdreleasedate", "blurayreleasedate", "releasedate"),
    }.items():
        value = _lookup(details, *keys)
        if value not in (None, "", []):
            edition[output] = value
    title = _clean(raw.get("title", "")) if isinstance(raw.get("title", ""), str) else ""
    payload = {
        "source_id": f"ucsd2018:{raw['asin']}:{occurrence}", "raw_evidence_id": source_id,
        "source_kind": "ucsd_2018", "url": METADATA_URL,
        "snapshot_sha256": hashlib.sha256(rawline).hexdigest(), "acquired_at": acquired_at,
        "record_locator": f"line:{line};file_sha256:{file_sha256};raw_offsets:{raw_start_offset}:{raw_end_offset}",
        "product_id": raw["asin"], "title": title or None,
        "classification": classification, "classification_evidence": evidence,
        "edition": edition,
        "directors": [{"name": name, "billing_order": i} for i, name in enumerate(_values(_lookup(details, "director", "directors")))],
        "cast": [{"name": name, "billing_order": i} for i, name in enumerate(_values(_lookup(details, "actor", "actors", "cast")))],
        "starring": [], "genres": [],
        "metadata_scope": "2018 product metadata linked by exact ASIN; source review period is 1997-2012; no historical edition continuity assumed.",
    }
    # Neither years in titles nor `date`/DVD Release Date are theatrical dates.
    # A collection has no component movies unless an independently verified
    # structured source explicitly enumerates them.
    if classification == "collection":
        payload["movies"] = []
    return payload


def _acquired(path: Path) -> tuple[str, str]:
    for manifest in (path.with_suffix(path.suffix + ".manifest.json"), path.with_suffix(".manifest.json")):
        if manifest.exists():
            try:
                value = json.loads(manifest.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    continue
                for key in ("acquired_at", "downloaded_at", "completed_at"):
                    if value.get(key):
                        parsed = datetime.fromisoformat(value[key].replace("Z", "+00:00"))
                        if parsed.tzinfo:
                            return parsed.astimezone(timezone.utc).isoformat(timespec="seconds"), f"manifest:{manifest.name}:{key}"
            except (ValueError, KeyError, TypeError):
                pass
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"), "local_source_file_mtime; metadata extraction date is not asserted"


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Nonstandard JSON numeric constant: {value}")


def import_ucsd(source_path: str | Path, db_path: str | Path, output_path: str | Path) -> dict:
    """Import matching ASIN evidence and atomically publish normalized JSONL.

    Full gzip EOF/CRC must pass. Unmatched ASINs are counted, never inserted into
    the product inventory. Malformed records remain in metadata_quarantine.
    One SQLite transaction covers the file; raw evidence is immutable on rerun.
    """
    source_path = Path(source_path).resolve()
    output_path = Path(output_path).resolve()
    if source_path == output_path:
        raise ValueError("output_path must differ from source_path")
    initial = source_path.stat()
    file_hash = sha256_file(source_path)
    acquired_at, basis = _acquired(source_path)
    counts = dict(read_count=0, matched_count=0, unmatched_count=0, invalid_count=0,
                  duplicate_asin_count=0, duplicate_record_count=0,
                  classification_counts={name: 0 for name in CLASSIFICATIONS})
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(output_path.name + "." + uuid.uuid4().hex + ".tmp")
    with closing(connect(db_path)) as connection:
        initialize(connection)
        connection.executescript(SCHEMA)
        connection.execute("CREATE TEMP TABLE metadata_seen_asin (asin TEXT PRIMARY KEY, occurrence INTEGER NOT NULL)")
        with connection:
            connection.execute("""INSERT INTO metadata_file(file_sha256,path,url,bytes,acquired_at,
                acquired_at_basis,status,rule_version) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(file_sha256) DO UPDATE SET status='running',error=NULL""",
                (file_hash, str(source_path), METADATA_URL, initial.st_size, acquired_at, basis, "running", RULE_VERSION))
            registered = connection.execute("SELECT acquired_at,acquired_at_basis FROM metadata_file WHERE file_sha256=?", (file_hash,)).fetchone()
            acquired_at, basis = registered["acquired_at"], registered["acquired_at_basis"]
        try:
            with connection, gzip.open(source_path, "rb") as source, temporary.open("w", encoding="utf-8", newline="\n") as output:
                offset = 0
                for line_number, rawline in enumerate(source, 1):
                    start_offset, offset = offset, offset + len(rawline)
                    if not rawline.strip():
                        continue
                    counts["read_count"] += 1
                    source_id = f"{file_hash}:{line_number}"
                    try:
                        decoded = rawline.decode("utf-8", errors="strict")
                        raw = json.loads(decoded, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
                        if not isinstance(raw, dict):
                            raise ValueError("Metadata row must be a JSON object")
                        asin = raw.get("asin")
                        if not isinstance(asin, str) or not re.fullmatch(r"[A-Z0-9]{10}", asin):
                            raise ValueError("Missing or invalid 10-character ASIN")
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                        counts["invalid_count"] += 1
                        connection.execute("INSERT OR IGNORE INTO metadata_quarantine VALUES (?,?,?,?,?,?,?)",
                                           (source_id, file_hash, line_number, start_offset, offset, rawline, str(exc)))
                        continue
                    if not connection.execute("SELECT 1 FROM product WHERE product_id=?", (asin,)).fetchone():
                        counts["unmatched_count"] += 1
                        continue
                    normalized = normalize_metadata(raw, source_id=source_id, file_sha256=file_hash,
                                                    line=line_number, rawline=rawline, acquired_at=acquired_at,
                                                    occurrence=1, raw_start_offset=start_offset, raw_end_offset=offset)
                    occurrence = connection.execute("""INSERT INTO metadata_seen_asin VALUES (?,1)
                        ON CONFLICT(asin) DO UPDATE SET occurrence=occurrence+1 RETURNING occurrence""", (asin,)).fetchone()[0]
                    normalized["source_id"] = f"ucsd2018:{asin}:{occurrence}"
                    if occurrence > 1:
                        counts["duplicate_record_count"] += 1
                        if occurrence == 2:
                            counts["duplicate_asin_count"] += 1
                    classification = normalized["classification"]
                    counts["matched_count"] += 1
                    counts["classification_counts"][classification] += 1
                    line = _json(normalized)
                    connection.execute("INSERT OR IGNORE INTO metadata_product VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (source_id, file_hash, line_number, start_offset, offset, asin,
                         normalized["snapshot_sha256"], rawline, decoded,
                         normalized["title"], classification, _json(normalized["classification_evidence"]), line))
                    connection.execute("INSERT OR IGNORE INTO metadata_feed_member VALUES (?,?,?,?,?)",
                                       (file_hash, normalized["source_id"], source_id, asin, occurrence))
                    output.write(line + "\n")
                # gzip iteration checks CRC; no truncated input is ever complete.
                final = source_path.stat()
                if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
                    raise ValueError("Metadata source changed while importing")
                if counts["read_count"] != sum(counts[key] for key in ("matched_count", "unmatched_count", "invalid_count")):
                    raise ValueError("Metadata count reconciliation failed")
                output.flush()
                os.fsync(output.fileno())
                connection.execute("""UPDATE metadata_file SET status='complete',gzip_verified=1,
                    read_count=?,matched_count=?,unmatched_count=?,invalid_count=?,completed_at=?,error=NULL
                    WHERE file_sha256=?""", (counts["read_count"], counts["matched_count"], counts["unmatched_count"], counts["invalid_count"], utc_now(), file_hash))
            os.replace(temporary, output_path)
            has_source_record = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_record'").fetchone()
            stale_count = 0
            if has_source_record:
                stale_count = connection.execute("""SELECT count(*) FROM source_record s
                    WHERE s.source_kind='ucsd_2018' AND s.is_current=1
                    AND NOT EXISTS (SELECT 1 FROM metadata_feed_member m
                        WHERE m.file_sha256=? AND m.source_id=s.source_id)""", (file_hash,)).fetchone()[0]
            counts["stale_prior_source_count"] = stale_count
            counts["feed_sync_required"] = bool(stale_count)
            counts["source_membership_ready"] = True
        except BaseException as exc:
            with connection:
                connection.execute("UPDATE metadata_file SET status='failed',error=? WHERE file_sha256=?", (str(exc), file_hash))
            temporary.unlink(missing_ok=True)
            raise
    return dict(counts, file_sha256=file_hash, source_path=str(source_path), output_path=str(output_path),
                acquired_at=acquired_at, acquired_at_basis=basis, gzip_verified=True, status="complete",
                source_identity="ucsd2018:ASIN:within-file-occurrence; raw evidence identity=filehash:line",
                feed_membership_table="metadata_feed_member; filter file_sha256 to obtain the complete imported feed membership",
                source_identity_limit="Occurrence numbers retain all duplicate-ASIN candidates. Across a later source edition, removed occurrence slots require explicit feed-level invalidation of prior source_record rows.")
