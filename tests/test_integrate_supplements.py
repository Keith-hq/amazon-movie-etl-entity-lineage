import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from scripts.integrate_supplements import integrate


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixtures(root: Path):
    warehouse, parent, credits, review = [root / n for n in ('warehouse.db', 'parent.db', 'credits.db', 'review.jsonl')]
    with sqlite3.connect(warehouse) as db:
        db.executescript("""
        CREATE TABLE product(product_id TEXT PRIMARY KEY);
        INSERT INTO product VALUES ('A');
        CREATE TABLE movie(movie_id TEXT PRIMARY KEY, imdb_id TEXT);
        INSERT INTO movie VALUES ('M','tt1');
        CREATE TABLE person(person_id TEXT PRIMARY KEY,external_id TEXT,canonical_name TEXT);
        CREATE VIEW current_movie_person AS SELECT 'M' AS movie_id,'P' AS person_id,'cast' AS role,1 AS billing_order WHERE 0;
        """)
    with sqlite3.connect(parent) as db:
        db.executescript("""
        CREATE TABLE source_file(sha256 TEXT,url TEXT,path TEXT,bytes INTEGER,verified_gzip INTEGER,acquired_at TEXT,acquired_at_basis TEXT);
        INSERT INTO source_file VALUES ('hash','url','path',1,1,NULL,'unknown');
        CREATE TABLE parent_record(source_id TEXT,source_sha256 TEXT,line_number INTEGER,uncompressed_start INTEGER,uncompressed_end INTEGER,raw_line_sha256 TEXT,parent_asin TEXT,raw_json TEXT);
        INSERT INTO parent_record VALUES ('S','hash',1,0,1,'rh','A','{}');
        CREATE TABLE inventory_candidate(product_id TEXT,source_id TEXT,matching_basis TEXT,already_mapped_to_work INTEGER);
        INSERT INTO inventory_candidate VALUES ('A','S','exact',0);
        CREATE TABLE parent_field(source_id TEXT,field_locator TEXT,value_json TEXT);
        INSERT INTO parent_field VALUES ('S','title','"Title"');
        """)
    with sqlite3.connect(credits) as db:
        db.executescript("""
        CREATE TABLE existing_work(movie_id TEXT,imdb_id TEXT);
        INSERT INTO existing_work VALUES ('M','tt1');
        CREATE TABLE person(external_id TEXT,canonical_name TEXT);
        INSERT INTO person VALUES ('nm1','Person');
        CREATE TABLE source_record(source_sha256 TEXT,line_number INTEGER,raw_sha256 TEXT,source_url TEXT,raw_tsv TEXT);
        INSERT INTO source_record VALUES ('p',1,'ph','url','person'),('c',2,'ch','url','credit');
        CREATE TABLE credit_assertion(movie_id TEXT,person_id TEXT,role TEXT,billing_order INTEGER,discovered_via_product_id TEXT,person_source_sha256 TEXT,person_source_line INTEGER,credit_source_sha256 TEXT,credit_source_line INTEGER);
        INSERT INTO credit_assertion VALUES ('M','nm1','cast',1,'A','p',1,'c',2);
        """)
    review.write_text(json.dumps({'product_id':'A','imdb_id':'tt1','comparison':'same','disposition':'candidate_pending_edition_confirmation'}) + '\n', encoding='utf8')
    return warehouse, parent, credits, review


def test_import_replay_and_lineage(tmp_path):
    warehouse, parent, credits, review = fixtures(tmp_path)
    hashes = [file_hash(p) for p in (parent, credits, review)]
    first = integrate(warehouse, parent, credits, review, hashes)
    second = integrate(warehouse, parent, credits, review, hashes)
    assert first['counts']['sup_parent_field'] == 1
    assert not any(second['inserted'].values())
    with sqlite3.connect(warehouse) as db:
        assert db.execute('SELECT product_id,field_locator FROM sup_product_field_lineage').fetchone() == ('A','title')
        assert db.execute('SELECT movie_id,imdb_person_id FROM combined_current_cast').fetchone() == ('M','nm1')
        assert db.execute('SELECT credit_raw_tsv FROM sup_credit_lineage').fetchone() == ('credit',)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_hash_and_identity_fail_without_partial_changes(tmp_path):
    warehouse, parent, credits, review = fixtures(tmp_path)
    hashes = [file_hash(p) for p in (parent, credits, review)]
    with pytest.raises(ValueError, match='hash mismatch'):
        integrate(warehouse, parent, credits, review, ['wrong', *hashes[1:]])
    with sqlite3.connect(warehouse) as db:
        db.execute("UPDATE movie SET imdb_id='tt2'")
    with pytest.raises(ValueError, match='identity mismatch'):
        integrate(warehouse, parent, credits, review, hashes)
    with sqlite3.connect(warehouse) as db:
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='sup_source_file'").fetchone()[0] == 0


def test_historical_input_and_hash_requirement(tmp_path):
    warehouse, parent, credits, review = fixtures(tmp_path)
    historical = tmp_path / 'historical.db'
    with sqlite3.connect(historical) as db:
        db.executescript("""
        CREATE TABLE source_file(sha256 TEXT,url TEXT,bytes INTEGER,acquired_at TEXT);
        INSERT INTO source_file VALUES ('old','url',10,'date');
        CREATE TABLE product_record(source_sha256 TEXT,line_number INTEGER,product_id TEXT,uncompressed_start INTEGER,uncompressed_end INTEGER,raw_line_sha256 TEXT,raw_json TEXT);
        INSERT INTO product_record VALUES ('old',1,'A',0,10,'raw','{}');
        """)
    hashes = [file_hash(p) for p in (parent, credits, review, historical)]
    with pytest.raises(ValueError, match='Each input'):
        integrate(warehouse, parent, credits, review, hashes[:-1], historical)
    result = integrate(warehouse, parent, credits, review, hashes, historical)
    assert result['counts']['sup_historical_record'] == 1
    with sqlite3.connect(warehouse) as db:
        assert db.execute('SELECT product_id,raw_line_sha256 FROM sup_historical_record').fetchone() == ('A','raw')
