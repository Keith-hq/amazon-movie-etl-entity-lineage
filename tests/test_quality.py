import gzip
import json
from pathlib import Path
import sqlite3
import pytest
from amazon_etl.ingest import ingest,connect
from amazon_etl.quality import quality,release_reviews,export_products

def make_db(tmp_path):
    source=tmp_path/'source.gz'
    block=(b'product/productId: B000000001\nreview/userId: U1\nreview/profileName: Name\nreview/helpfulness: 0/0\n'
           b'review/score: 5.0\nreview/time: 1000000000\nreview/summary: Summary\nreview/text: Text\n\n')
    with gzip.open(source,'wb') as stream:stream.write(block+block)
    path=tmp_path/'warehouse.sqlite'
    ingest(source,path)
    return path

def test_sample_never_passes_production_gate(tmp_path):
    db=make_db(tmp_path)
    report=quality(db)
    assert not report['raw_review_release_ready']
    assert report['counts']['reviews']==2 and report['duplicate_reviews']==1
    assert all(c['passed'] for c in report['checks'] if c['name']!='independent_source_census')
    assert not next(c for c in report['checks'] if c['name']=='independent_source_census')['passed']
    with pytest.raises(ValueError,match='release rejected'):release_reviews(db,tmp_path/'release')
    assert not (tmp_path/'release').exists()

def test_relations_and_status_corruption_are_detected(tmp_path):
    db=make_db(tmp_path)
    con=connect(db)
    con.execute("UPDATE product SET crawl_status='invented_success'")
    con.execute('DELETE FROM review_mapping WHERE source_review_id=(SELECT source_review_id FROM review LIMIT 1)')
    con.commit();con.close()
    report=quality(db,expected={'reviews':2,'products':1,'users':1})
    failed={c['name'] for c in report['checks'] if not c['passed']}
    assert 'mapping_complete' in failed and 'crawl_states_exhaustive' in failed
    assert not report['raw_review_release_ready']

def test_accounting_detects_missing_record_and_source_incompletion(tmp_path):
    db=make_db(tmp_path)
    con=connect(db);con.execute("UPDATE source_file SET record_count=3,status='interrupted'");con.commit();con.close()
    report=quality(db,expected={'reviews':2,'products':1,'users':1})
    failed={c['name'] for c in report['checks'] if not c['passed']}
    assert {'record_accounting','all_sources_complete'}<=failed

def test_foreign_key_corruption_is_independently_detected(tmp_path):
    db=make_db(tmp_path)
    con=sqlite3.connect(db)
    con.execute('PRAGMA foreign_keys=OFF')
    con.execute("UPDATE review_mapping SET logical_review_id='missing'")
    con.commit();con.close()
    report=quality(db)
    assert any(c['name']=='foreign_keys' and not c['passed'] for c in report['checks'])

def test_manifest_retains_uncertain_products(tmp_path):
    db=make_db(tmp_path)
    export_products(db,tmp_path/'export')
    text=(tmp_path/'export/product_manifest.csv').read_text(encoding='utf-8-sig')
    assert 'B000000001' in text and 'not_collected' in text and 'uncertain' in text


def test_exact_set_audits_detect_wrong_mappings_and_canonical_product(tmp_path):
    db=make_db(tmp_path)
    con=sqlite3.connect(db)
    con.execute("UPDATE review_mapping SET logical_review_id='wrong'")
    con.execute("INSERT INTO product(product_id) VALUES ('OTHER')")
    con.execute("UPDATE logical_review SET product_id='OTHER',canonical_source_review_id='missing'")
    con.commit();con.close()
    report=quality(db,expected={'reviews':2,'products':2,'users':1})
    failed={c['name'] for c in report['checks'] if not c['passed']}
    assert {'mapping_consistent','no_cross_product_dedup','no_orphan_canonical_review'}<=failed


def test_combined_domain_scan_detects_independent_errors(tmp_path):
    db=make_db(tmp_path)
    con=sqlite3.connect(db)
    con.execute('PRAGMA ignore_check_constraints=ON')
    con.execute("UPDATE review SET score=9,helpful_votes=2,total_votes=1,review_time_utc='wrong',raw_end_offset=0")
    con.commit();con.close()
    report=quality(db,expected={'reviews':2,'products':1,'users':1})
    failed={c['name'] for c in report['checks'] if not c['passed']}
    assert {'score_domain','helpfulness_domain','utc_semantics','raw_locator'}<=failed
