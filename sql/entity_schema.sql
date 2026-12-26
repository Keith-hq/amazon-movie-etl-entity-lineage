-- SQLite reference implementation. Raw review ingestion creates product first.
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS entity_run (
 run_id TEXT PRIMARY KEY, rule_version TEXT NOT NULL, input_path TEXT NOT NULL,
 input_sha256 TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
 status TEXT NOT NULL, inserted_count INTEGER NOT NULL DEFAULT 0,
 updated_count INTEGER NOT NULL DEFAULT 0, quarantined_count INTEGER NOT NULL DEFAULT 0,
 merged_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS source_record (
 source_record_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_kind TEXT NOT NULL,
 url TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64),
 payload_sha256 TEXT NOT NULL, acquired_at TEXT NOT NULL, record_locator TEXT NOT NULL,
 raw_json TEXT NOT NULL, is_current INTEGER NOT NULL CHECK(is_current IN (0,1)),
 run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 UNIQUE(source_id,snapshot_sha256,payload_sha256)
);
CREATE INDEX IF NOT EXISTS ix_source_current ON source_record(source_id,is_current);
CREATE TABLE IF NOT EXISTS source_integration (
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id), rule_version TEXT NOT NULL,
 PRIMARY KEY(source_record_id,rule_version)
);
CREATE TABLE IF NOT EXISTS entity_feed_sync (
 source_kind TEXT NOT NULL, file_sha256 TEXT NOT NULL, rule_version TEXT NOT NULL,
 member_count INTEGER NOT NULL, retired_count INTEGER NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id), completed_at TEXT NOT NULL,
 PRIMARY KEY(source_kind,file_sha256,rule_version)
);
CREATE TABLE IF NOT EXISTS movie (
 movie_id TEXT PRIMARY KEY, title TEXT, original_title TEXT, release_year INTEGER,
 release_date TEXT, release_precision TEXT CHECK(release_precision IN ('year','month','day') OR release_precision IS NULL),
 release_region TEXT, release_type TEXT, date_semantics TEXT,
 imdb_id TEXT, quality_status TEXT NOT NULL DEFAULT 'unresolved'
);
CREATE TABLE IF NOT EXISTS movie_identity (
 identity_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 PRIMARY KEY(identity_key,movie_id)
);
CREATE INDEX IF NOT EXISTS ix_movie_identity ON movie_identity(identity_key);
CREATE TABLE IF NOT EXISTS movie_identity_evidence (
 identity_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL,
 PRIMARY KEY(identity_key,movie_id,source_record_id,rule_version)
);
CREATE INDEX IF NOT EXISTS ix_identity_evidence_key ON movie_identity_evidence(identity_key);
CREATE TABLE IF NOT EXISTS movie_title_index (
 title_key TEXT NOT NULL, movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 PRIMARY KEY(title_key,movie_id)
);
CREATE TABLE IF NOT EXISTS person (
 person_id TEXT PRIMARY KEY, canonical_name TEXT, external_id TEXT,
 quality_status TEXT NOT NULL DEFAULT 'unresolved'
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_external ON person(external_id) WHERE external_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS person_alias (
 person_id TEXT NOT NULL REFERENCES person(person_id), name TEXT NOT NULL,
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL, PRIMARY KEY(person_id,name,source_record_id,rule_version)
);
CREATE TABLE IF NOT EXISTS product_movie (
 product_id TEXT NOT NULL REFERENCES product(product_id), movie_id TEXT NOT NULL REFERENCES movie(movie_id),
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 relation_type TEXT NOT NULL CHECK(relation_type IN ('edition_of','contains')),
 match_status TEXT NOT NULL, evidence_json TEXT NOT NULL, rule_version TEXT NOT NULL,
 PRIMARY KEY(product_id,movie_id,source_record_id,rule_version)
);
CREATE TABLE IF NOT EXISTS product_edition (
 product_id TEXT PRIMARY KEY REFERENCES product(product_id),
 metadata_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movie_person (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), person_id TEXT NOT NULL REFERENCES person(person_id),
 role TEXT NOT NULL CHECK(role IN ('director','cast','starring')),
 billing_order INTEGER, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 rule_version TEXT NOT NULL, PRIMARY KEY(movie_id,person_id,role,source_record_id,rule_version)
);
CREATE TABLE IF NOT EXISTS movie_genre (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), genre TEXT NOT NULL,
 assertion_id TEXT NOT NULL, PRIMARY KEY(movie_id,genre)
);
CREATE TABLE IF NOT EXISTS movie_release (
 movie_id TEXT NOT NULL REFERENCES movie(movie_id), release_value TEXT NOT NULL,
 precision TEXT NOT NULL CHECK(precision IN ('year','month','day')),
 region TEXT, release_type TEXT, date_semantics TEXT NOT NULL,
 source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 assertion_id TEXT NOT NULL, rule_version TEXT NOT NULL,
 PRIMARY KEY(movie_id,source_record_id,release_value,rule_version)
);
CREATE TABLE IF NOT EXISTS field_assertion (
 assertion_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('movie','person','product')),
 entity_id TEXT NOT NULL, field_name TEXT NOT NULL, raw_value TEXT,
 normalized_value TEXT, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 field_locator TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('extracted','normalized')),
 operation TEXT NOT NULL, rule_id TEXT NOT NULL, rule_version TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id), created_at TEXT NOT NULL,
 confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
 quality_status TEXT NOT NULL, missing_reason TEXT, evidence_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_assertion_entity ON field_assertion(entity_type,entity_id,field_name);
CREATE INDEX IF NOT EXISTS ix_assertion_source ON field_assertion(source_record_id);
CREATE TABLE IF NOT EXISTS assertion_edge (
 parent_assertion_id TEXT NOT NULL REFERENCES field_assertion(assertion_id),
 child_assertion_id TEXT NOT NULL REFERENCES field_assertion(assertion_id),
 operation TEXT NOT NULL, rule_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 PRIMARY KEY(parent_assertion_id,child_assertion_id)
);
CREATE INDEX IF NOT EXISTS ix_assertion_edge_child ON assertion_edge(child_assertion_id,parent_assertion_id);
CREATE TABLE IF NOT EXISTS field_selection (
 selection_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
 field_name TEXT NOT NULL, selected_assertion_id TEXT REFERENCES field_assertion(assertion_id),
 normalized_value TEXT, candidate_assertion_ids TEXT NOT NULL, decision TEXT NOT NULL,
 reason TEXT NOT NULL, rule_version TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id),
 created_at TEXT NOT NULL, is_current INTEGER NOT NULL CHECK(is_current IN (0,1))
);
CREATE INDEX IF NOT EXISTS ix_selection_entity ON field_selection(entity_type,entity_id,field_name,is_current);
CREATE TABLE IF NOT EXISTS merge_decision (
 decision_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, source_record_id TEXT NOT NULL REFERENCES source_record(source_record_id),
 source_entity_key TEXT NOT NULL, target_entity_id TEXT NOT NULL, candidate_entity_id TEXT,
 decision TEXT NOT NULL CHECK(decision IN ('auto_merge','new_entity','review','do_not_merge')),
 confidence REAL NOT NULL, threshold REAL NOT NULL, evidence_json TEXT NOT NULL,
 reason TEXT NOT NULL, rule_version TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES entity_run(run_id)
);
CREATE TABLE IF NOT EXISTS entity_quality_issue (
 issue_id TEXT PRIMARY KEY, source_record_id TEXT REFERENCES source_record(source_record_id),
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, field_name TEXT,
 code TEXT NOT NULL, message TEXT NOT NULL, rule_version TEXT NOT NULL,
 run_id TEXT NOT NULL REFERENCES entity_run(run_id)
);
CREATE VIEW IF NOT EXISTS current_product_movie AS
 SELECT pm.* FROM product_movie pm
 JOIN source_record s USING(source_record_id)
 JOIN field_assertion a ON a.entity_type='product' AND a.entity_id=pm.product_id
   AND a.field_name='movie_ids' AND a.source_record_id=pm.source_record_id
   AND a.rule_version=pm.rule_version AND a.normalized_value=json_quote(pm.movie_id)
 JOIN field_selection fs ON fs.selected_assertion_id=a.assertion_id AND fs.is_current=1
 WHERE s.is_current=1;
CREATE VIEW IF NOT EXISTS current_movie_person AS
 SELECT mp.* FROM movie_person mp
 JOIN source_record s USING(source_record_id)
 JOIN field_assertion a ON a.entity_type='movie' AND a.entity_id=mp.movie_id
   AND a.field_name=CASE mp.role WHEN 'director' THEN 'directors' WHEN 'cast' THEN 'cast' ELSE 'starring' END
   AND a.source_record_id=mp.source_record_id AND a.rule_version=mp.rule_version
   AND a.normalized_value=json_quote(mp.person_id)
 JOIN field_selection fs ON fs.selected_assertion_id=a.assertion_id AND fs.is_current=1
 WHERE s.is_current=1;
CREATE VIEW IF NOT EXISTS current_movie_release AS
 SELECT mr.* FROM movie_release mr JOIN source_record s USING(source_record_id) WHERE s.is_current=1;
