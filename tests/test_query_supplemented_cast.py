import json
import sqlite3

import pytest

from scripts.query_supplemented_cast import query


@pytest.fixture
def databases(tmp_path):
    warehouse = tmp_path / 'warehouse.sqlite'
    with sqlite3.connect(warehouse) as db:
        db.executescript('''
            CREATE TABLE movie(movie_id TEXT, imdb_id TEXT, title TEXT);
            CREATE TABLE field_selection(entity_type TEXT,entity_id TEXT,field_name TEXT,is_current INTEGER,selected_assertion_id TEXT);
            CREATE TABLE field_assertion(assertion_id TEXT,source_record_id TEXT,stage TEXT,normalized_value TEXT,
                rule_version TEXT,field_locator TEXT,operation TEXT,raw_value TEXT);
            CREATE TABLE source_record(source_record_id TEXT,source_id TEXT,source_kind TEXT,url TEXT,snapshot_sha256 TEXT,record_locator TEXT,is_current INTEGER);
            CREATE TABLE movie_person(movie_id TEXT,person_id TEXT,role TEXT,source_record_id TEXT,rule_version TEXT,billing_order INTEGER);
            CREATE TABLE person(person_id TEXT,external_id TEXT,canonical_name TEXT);
            CREATE TABLE assertion_edge(parent_assertion_id TEXT,child_assertion_id TEXT);
            INSERT INTO movie VALUES ('m1','tt1','A Movie');
            INSERT INTO person VALUES ('p1','nm1','First Actor');
            INSERT INTO source_record VALUES ('s1','source1','imdb_dataset','https://example.org','sha1','line:1',1);
            INSERT INTO field_assertion VALUES ('a1','s1','normalized','"p1"','r1','cast[0]','normalize','"First Actor"');
            INSERT INTO field_selection VALUES ('movie','m1','cast',1,'a1');
            INSERT INTO movie_person VALUES ('m1','p1','cast','s1','r1',1);
        ''')
    supplement = tmp_path / 'supplement.sqlite'
    with sqlite3.connect(supplement) as db:
        db.executescript('''
            CREATE TABLE existing_work(movie_id TEXT,imdb_id TEXT);
            CREATE TABLE credit_lineage(movie_id TEXT,person_id TEXT,canonical_name TEXT,billing_order INTEGER,
                person_url TEXT,person_file_sha256 TEXT,person_line INTEGER,person_row_sha256 TEXT,person_raw_tsv TEXT,
                credit_url TEXT,credit_file_sha256 TEXT,credit_line INTEGER,credit_row_sha256 TEXT,credit_raw_tsv TEXT,
                discovered_via_product_id TEXT);
            INSERT INTO existing_work VALUES ('m1','tt1');
            INSERT INTO credit_lineage VALUES ('m1','nm1','First Actor',1,'https://example.org/person','pfile',2,'prow','nm1\tFirst Actor',
                'https://example.org/credit','cfile',3,'crow','tt1\tnm1','B123456789');
            INSERT INTO credit_lineage VALUES ('m1','nm2','Second Actor',2,'https://example.org/person','pfile',4,'prow2','nm2\tSecond Actor',
                'https://example.org/credit','cfile',5,'crow2','tt1\tnm2','B123456789');
        ''')
    return warehouse, supplement


def test_query_unites_current_and_supplement_evidence_readonly(databases):
    warehouse, supplement = databases
    before = (warehouse.stat().st_mtime_ns, supplement.stat().st_mtime_ns)
    result = query(warehouse, supplement, imdb_id='tt1')
    actors = {actor['imdb_person_id']: actor for actor in result['cast']}
    assert set(actors) == {'nm1', 'nm2'}
    assert {source['origin'] for source in actors['nm1']['sources']} == {
        'warehouse_current_selection', 'independent_imdb_credit_supplement'}
    assert actors['nm2']['sources'][0]['credit_source']['line'] == 5
    assert query(warehouse, supplement, movie_id='m1') == result
    assert before == (warehouse.stat().st_mtime_ns, supplement.stat().st_mtime_ns)
    json.dumps(result)


def test_query_rejects_conflicting_work_identity(databases):
    warehouse, supplement = databases
    with sqlite3.connect(supplement) as db:
        db.execute("UPDATE existing_work SET imdb_id='tt2'")
    with pytest.raises(ValueError, match='does not match'):
        query(warehouse, supplement, imdb_id='tt1')
