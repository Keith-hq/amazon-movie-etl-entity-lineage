-- SQLite 3: immutable source records, conservative exact deduplication, resumable ingestion.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS source_file (
    file_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE CHECK(length(sha256) = 64),
    path TEXT NOT NULL,
    url TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK(bytes >= 0),
    acquired_at TEXT NOT NULL,
    encoding TEXT,
    encoding_decision TEXT,
    uncompressed_bytes INTEGER,
    gzip_verified INTEGER NOT NULL DEFAULT 0 CHECK(gzip_verified IN (0,1)),
    status TEXT NOT NULL DEFAULT 'registered',
    parser_version TEXT NOT NULL,
    record_count INTEGER NOT NULL DEFAULT 0,
    valid_count INTEGER NOT NULL DEFAULT 0,
    quarantine_count INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS etl_run (
    run_id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    file_id TEXT REFERENCES source_file(file_id),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    read_count INTEGER NOT NULL DEFAULT 0,
    inserted_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    quarantined_count INTEGER NOT NULL DEFAULT 0,
    merged_count INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS product (
    product_id TEXT PRIMARY KEY,
    crawl_status TEXT NOT NULL DEFAULT 'not_collected',
    crawl_reason TEXT DEFAULT 'Product discovered in source reviews; collection pending.',
    classification TEXT NOT NULL DEFAULT 'uncertain'
);

CREATE TABLE IF NOT EXISTS reviewer (
    reviewer_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS logical_review (
    logical_review_id TEXT PRIMARY KEY,
    canonical_source_review_id TEXT NOT NULL,
    product_id TEXT NOT NULL REFERENCES product(product_id),
    dedup_rule TEXT NOT NULL DEFAULT 'exact-all-eight-raw-fields-v1'
);

CREATE TABLE IF NOT EXISTS review (
    source_review_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL REFERENCES source_file(file_id),
    record_number INTEGER NOT NULL CHECK(record_number > 0),
    product_id TEXT NOT NULL REFERENCES product(product_id),
    reviewer_id TEXT NOT NULL REFERENCES reviewer(reviewer_id),
    profile_name TEXT NOT NULL,
    helpfulness_raw TEXT NOT NULL,
    helpful_votes INTEGER,
    total_votes INTEGER,
    score REAL NOT NULL CHECK(score >= 1 AND score <= 5),
    review_time INTEGER,
    review_time_utc TEXT,
    summary TEXT NOT NULL,
    review_text TEXT NOT NULL,
    logical_review_id TEXT NOT NULL REFERENCES logical_review(logical_review_id),
    raw_start_line INTEGER NOT NULL,
    raw_end_line INTEGER NOT NULL,
    raw_start_offset INTEGER NOT NULL,
    raw_end_offset INTEGER NOT NULL,
    source_encoding TEXT NOT NULL,
    score_raw TEXT NOT NULL,
    review_time_raw TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES etl_run(run_id),
    UNIQUE(file_id, record_number),
    CHECK((helpful_votes IS NULL AND total_votes IS NULL) OR
          (helpful_votes >= 0 AND total_votes >= helpful_votes)),
    CHECK((review_time IS NULL) = (review_time_utc IS NULL))
);

CREATE TABLE IF NOT EXISTS review_mapping (
    source_review_id TEXT PRIMARY KEY REFERENCES review(source_review_id),
    logical_review_id TEXT NOT NULL REFERENCES logical_review(logical_review_id),
    rule_version TEXT NOT NULL DEFAULT 'exact-all-eight-raw-fields-v1'
);

CREATE TABLE IF NOT EXISTS quarantine (
    source_review_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL REFERENCES source_file(file_id),
    record_number INTEGER NOT NULL,
    raw_start_line INTEGER NOT NULL,
    raw_end_line INTEGER NOT NULL,
    raw_start_offset INTEGER NOT NULL,
    raw_end_offset INTEGER NOT NULL,
    reasons_json TEXT NOT NULL,
    raw_bytes BLOB NOT NULL,
    run_id TEXT NOT NULL REFERENCES etl_run(run_id),
    UNIQUE(file_id, record_number)
);

CREATE TABLE IF NOT EXISTS quality_issue (
    issue_id TEXT PRIMARY KEY,
    source_review_id TEXT NOT NULL REFERENCES review(source_review_id),
    file_id TEXT NOT NULL REFERENCES source_file(file_id),
    record_number INTEGER NOT NULL,
    field_name TEXT NOT NULL,
    raw_value TEXT,
    issue_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES etl_run(run_id)
);

CREATE TABLE IF NOT EXISTS ingest_checkpoint (
    file_id TEXT PRIMARY KEY REFERENCES source_file(file_id),
    record_number INTEGER NOT NULL DEFAULT 0,
    raw_end_line INTEGER NOT NULL DEFAULT 0,
    raw_end_offset INTEGER NOT NULL DEFAULT 0,
    valid_count INTEGER NOT NULL DEFAULT 0,
    quarantine_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    issue_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    parser_version TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_review_product ON review(product_id);
CREATE INDEX IF NOT EXISTS ix_review_reviewer ON review(reviewer_id);
CREATE INDEX IF NOT EXISTS ix_review_logical ON review(logical_review_id);
CREATE INDEX IF NOT EXISTS ix_mapping_logical ON review_mapping(logical_review_id);
CREATE INDEX IF NOT EXISTS ix_quarantine_file ON quarantine(file_id, record_number);
