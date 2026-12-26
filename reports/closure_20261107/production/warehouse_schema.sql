CREATE INDEX idx_crawl_attempt_product ON crawl_attempt(product_id);

CREATE INDEX ix_assertion_edge_child ON assertion_edge(child_assertion_id,parent_assertion_id);

CREATE INDEX ix_assertion_entity ON field_assertion(entity_type,entity_id,field_name);

CREATE INDEX ix_assertion_source ON field_assertion(source_record_id);

CREATE INDEX ix_identity_evidence_key ON movie_identity_evidence(identity_key);

CREATE INDEX ix_mapping_logical ON review_mapping(logical_review_id);

CREATE INDEX ix_metadata_feed_source ON metadata_feed_member(source_id,file_sha256);

CREATE INDEX ix_metadata_product_asin ON metadata_product(product_id);

CREATE INDEX ix_movie_identity ON movie_identity(identity_key);

CREATE INDEX ix_quarantine_file ON quarantine(file_id, record_number);

CREATE INDEX ix_review_logical ON review(logical_review_id);

CREATE INDEX ix_review_product ON review(product_id);

CREATE INDEX ix_review_reviewer ON review(reviewer_id);

CREATE INDEX ix_selection_entity ON field_selection(entity_type,entity_id,field_name,is_current);

CREATE INDEX ix_source_current ON source_record(source_id,is_current);

CREATE UNIQUE INDEX ux_person_external ON person(external_id) WHERE external_id IS NOT NULL;

CREATE TABLE assertion_edge (
 parent_assertion_id TEXT NOT NULL REFERENCES field_assertion(assertion_id),
 child_assertion_id TEXT NOT NULL REFERENCES field_assertion(assertion_id),
 operation TEXT NOT NULL, rule_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 PRIMARY KEY(parent_assertion_id,child_assertion_id)
);

CREATE TABLE crawl_attempt (
      attempt_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, product_id TEXT,
      source_type TEXT NOT NULL CHECK(source_type IN ('live','offline','cache','policy')),
      original_url TEXT NOT NULL, request_url TEXT NOT NULL, final_url TEXT,
      url_sha256 TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
      http_status INTEGER, crawl_status TEXT NOT NULL, reason TEXT,
      snapshot_path TEXT, content_sha256 TEXT,
      network_attempt INTEGER NOT NULL DEFAULT 0 CHECK(network_attempt IN (0,1)),
      retry_number INTEGER NOT NULL DEFAULT 0, redirect_chain_json TEXT NOT NULL DEFAULT '[]',
      rule_version TEXT NOT NULL,
      FOREIGN KEY(product_id) REFERENCES product(product_id));

CREATE TABLE crawl_import_batch (
          session_id TEXT PRIMARY KEY, source_db_path TEXT NOT NULL, source_db_sha256 TEXT NOT NULL,
          snapshot_count INTEGER NOT NULL, attempt_count INTEGER NOT NULL, product_count INTEGER NOT NULL,
          page_count INTEGER NOT NULL, imported_at TEXT NOT NULL, status TEXT NOT NULL,
          report_json TEXT NOT NULL);

CREATE TABLE entity_feed_sync (
 source_kind TEXT NOT NULL, file_sha256 TEXT NOT NULL, rule_version TEXT NOT NULL,
 member_count INTEGER NOT NULL, retired_count INTEGER NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id), completed_at TEXT NOT NULL,
 PRIMARY KEY(source_kind,file_sha256,rule_version)
);

CREATE TABLE entity_quality_issue (
 issue_id TEXT PRIMARY KEY, source_record_id TEXT REFERENCES source_record(source_record_id),
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, field_name TEXT,
 code TEXT NOT NULL, message TEXT NOT NULL, rule_version TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id)
);

CREATE TABLE entity_run (
 run_id TEXT PRIMARY KEY, rule_version TEXT NOT NULL, input_path TEXT NOT NULL,
 input_sha256 TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
 status TEXT NOT NULL, inserted_count INTEGER NOT NULL DEFAULT 0,
 updated_count INTEGER NOT NULL DEFAULT 0, quarantined_count INTEGER NOT NULL DEFAULT 0,
 merged_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE etl_run (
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

CREATE TABLE field_assertion (
 assertion_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('movie','person','product')),
 entity_id TEXT NOT NULL, field_name TEXT NOT NULL, raw_value TEXT,
 normalized_value TEXT, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 field_locator TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('extracted','normalized')),
 operation TEXT NOT NULL, rule_id TEXT NOT NULL, rule_version TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id), created_at TEXT NOT NULL,
 confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
 quality_status TEXT NOT NULL, missing_reason TEXT, evidence_json TEXT NOT NULL
);

CREATE TABLE field_selection (
 selection_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
 field_name TEXT NOT NULL, selected_assertion_id TEXT REFERENCES field_assertion(assertion_id),
 normalized_value TEXT, candidate_assertion_ids TEXT NOT NULL, decision TEXT NOT NULL,
 reason TEXT NOT NULL, rule_version TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 created_at TEXT NOT NULL, is_current INTEGER NOT NULL CHECK(is_current IN (0,1))
);

CREATE TABLE ingest_checkpoint (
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

CREATE TABLE logical_review (
    logical_review_id TEXT PRIMARY KEY,
    canonical_source_review_id TEXT NOT NULL,
    product_id TEXT NOT NULL REFERENCES product(product_id),
    dedup_rule TEXT NOT NULL DEFAULT 'exact-all-eight-raw-fields-v1'
);

CREATE TABLE merge_decision (
 decision_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 source_entity_key TEXT NOT NULL, target_entity_id TEXT NOT NULL, candidate_entity_id TEXT,
 decision TEXT NOT NULL CHECK(decision IN ('auto_merge','new_entity','review','do_not_merge')),
 confidence REAL NOT NULL, threshold REAL NOT NULL, evidence_json TEXT NOT NULL,
 reason TEXT NOT NULL, rule_version TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id)
);

CREATE TABLE metadata_feed_member (
    file_sha256 TEXT NOT NULL REFERENCES metadata_file(file_sha256),
    source_id TEXT NOT NULL,
    raw_evidence_id TEXT NOT NULL REFERENCES metadata_product(source_id),
    product_id TEXT NOT NULL REFERENCES product(product_id),
    occurrence INTEGER NOT NULL,
    PRIMARY KEY(file_sha256, source_id)
);

CREATE TABLE metadata_file (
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

CREATE TABLE metadata_product (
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

CREATE TABLE metadata_quarantine (
    source_id TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL REFERENCES metadata_file(file_sha256),
    line_number INTEGER NOT NULL,
    raw_start_offset INTEGER NOT NULL,
    raw_end_offset INTEGER NOT NULL,
    raw_bytes BLOB NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE movie (
 movie_id TEXT PRIMARY KEY, title TEXT, original_title TEXT, release_year INTEGER,
 release_date TEXT, release_precision TEXT CHECK(release_precision IN ('year','month','day') OR release_precision IS NULL),
 release_region TEXT, release_type TEXT, date_semantics TEXT,
 imdb_id TEXT, quality_status TEXT NOT NULL DEFAULT 'unresolved'
);

CREATE TABLE movie_genre (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), genre TEXT NOT NULL,
 assertion_id TEXT NOT NULL, PRIMARY KEY(movie_id,genre)
);

CREATE TABLE movie_identity (
 identity_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 PRIMARY KEY(identity_key,movie_id)
);

CREATE TABLE movie_identity_evidence (
 identity_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL,
 PRIMARY KEY(identity_key,movie_id,source_record_id,rule_version)
);

CREATE TABLE movie_person (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), person_id TEXT NOT NULL REFERENCES person(person_id),
 role TEXT NOT NULL CHECK(role IN ('director','cast','starring')),
 billing_order INTEGER, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL, PRIMARY KEY(movie_id,person_id,role,source_record_id,rule_version)
);

CREATE TABLE movie_release (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), release_value TEXT NOT NULL,
 precision TEXT NOT NULL CHECK(precision IN ('year','month','day')),
 region TEXT, release_type TEXT, date_semantics TEXT NOT NULL,
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 assertion_id TEXT NOT NULL, rule_version TEXT NOT NULL,
 PRIMARY KEY(movie_id,source_record_id,release_value,rule_version)
);

CREATE TABLE movie_title_index (
 title_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 PRIMARY KEY(title_key,movie_id)
);

CREATE TABLE person (
 person_id TEXT PRIMARY KEY, canonical_name TEXT, external_id TEXT,
 quality_status TEXT NOT NULL DEFAULT 'unresolved'
);

CREATE TABLE person_alias (
 person_id TEXT NOT NULL REFERENCES person(person_id), name TEXT NOT NULL,
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL, PRIMARY KEY(person_id,name,source_record_id,rule_version)
);

CREATE TABLE product (
    product_id TEXT PRIMARY KEY,
    crawl_status TEXT NOT NULL DEFAULT 'not_collected',
    crawl_reason TEXT DEFAULT 'Product discovered in source reviews; collection pending.',
    classification TEXT NOT NULL DEFAULT 'uncertain'
);

CREATE TABLE product_edition (
 product_id TEXT PRIMARY KEY REFERENCES product(product_id),
 metadata_json TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE product_movie (
 product_id TEXT NOT NULL REFERENCES product(product_id), movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 relation_type TEXT NOT NULL CHECK(relation_type IN ('edition_of','contains')),
 match_status TEXT NOT NULL, evidence_json TEXT NOT NULL, rule_version TEXT NOT NULL,
 PRIMARY KEY(product_id,movie_id,source_record_id,rule_version)
);

CREATE TABLE product_page (
      attempt_id TEXT PRIMARY KEY REFERENCES crawl_attempt(attempt_id),
      product_id TEXT NOT NULL REFERENCES product(product_id), source_type TEXT NOT NULL,
      url TEXT NOT NULL, snapshot_path TEXT NOT NULL, content_sha256 TEXT NOT NULL,
      metadata_json TEXT NOT NULL, classification TEXT NOT NULL, captured_at TEXT NOT NULL);

CREATE TABLE quality_issue (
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

CREATE TABLE quarantine (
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

CREATE TABLE review (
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

CREATE TABLE review_mapping (
    source_review_id TEXT PRIMARY KEY REFERENCES review(source_review_id),
    logical_review_id TEXT NOT NULL REFERENCES logical_review(logical_review_id),
    rule_version TEXT NOT NULL DEFAULT 'exact-all-eight-raw-fields-v1'
);

CREATE TABLE reviewer (
    reviewer_id TEXT PRIMARY KEY
);

CREATE TABLE source_file (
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

CREATE TABLE source_integration (
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id), rule_version TEXT NOT NULL,
 PRIMARY KEY(source_record_id,rule_version)
);

CREATE TABLE source_record (
 source_record_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_kind TEXT NOT NULL,
 url TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64),
 payload_sha256 TEXT NOT NULL, acquired_at TEXT NOT NULL, record_locator TEXT NOT NULL,
 raw_json TEXT NOT NULL, is_current INTEGER NOT NULL CHECK(is_current IN (0,1)),
 run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 UNIQUE(source_id,snapshot_sha256,payload_sha256)
);

CREATE VIEW current_movie_person AS
 SELECT mp.* FROM movie_person mp
 JOIN source_record s USING(source_record_id)
 JOIN field_assertion a ON a.entity_type='movie' AND a.entity_id=mp.movie_id
   AND a.field_name=CASE mp.role WHEN 'director' THEN 'directors' WHEN 'cast' THEN 'cast' ELSE 'starring' END
   AND a.source_record_id=mp.source_record_id AND a.rule_version=mp.rule_version
   AND a.normalized_value=json_quote(mp.person_id)
 JOIN field_selection fs ON fs.selected_assertion_id=a.assertion_id AND fs.is_current=1
 WHERE s.is_current=1;

CREATE VIEW current_movie_release AS
 SELECT mr.* FROM movie_release mr JOIN source_record s USING(source_record_id) WHERE s.is_current=1;

CREATE VIEW current_product_movie AS
 SELECT pm.* FROM product_movie pm
 JOIN source_record s USING(source_record_id)
 JOIN field_assertion a ON a.entity_type='product' AND a.entity_id=pm.product_id
   AND a.field_name='movie_ids' AND a.source_record_id=pm.source_record_id
   AND a.rule_version=pm.rule_version AND a.normalized_value=json_quote(pm.movie_id)
 JOIN field_selection fs ON fs.selected_assertion_id=a.assertion_id AND fs.is_current=1
 WHERE s.is_current=1;