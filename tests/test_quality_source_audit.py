"""Production certification binds the independent census to exact source bytes."""
import gzip
import json
from pathlib import Path

from amazon_etl import quality as quality_module
from amazon_etl import source_audit as audit_module
from amazon_etl.ingest import ingest
from amazon_etl.quality import quality, release_reviews


def make_source_and_db(tmp_path: Path):
    source = tmp_path / 'reviews.gz'
    record = (
        b'product/productId: B000000001\nreview/userId: U1\nreview/profileName: Name\n'
        b'review/helpfulness: 0/0\nreview/score: 5.0\nreview/time: 1000000000\n'
        b'review/summary: Summary\nreview/text: Text\n\n'
    )
    source.write_bytes(gzip.compress(record + record, mtime=0))
    db = tmp_path / 'warehouse.sqlite'
    ingest(source, db)
    return source, db


def tiny_baseline():
    return {'reviews': 2, 'products': 1, 'users': 1}


def write_independent_audit(source, output):
    report = audit_module.audit_source(source, output)
    assert report['certification_ready']
    return report


def test_production_baseline_requires_census_and_missing_evidence_fails_closed(tmp_path):
    source, db = make_source_and_db(tmp_path)
    report = quality(db)
    failed = {check['name'] for check in report['checks'] if not check['passed']}
    assert 'independent_source_census' in failed
    assert not report['raw_review_release_ready']
    assert report['independent_source_audit']['errors']
    try:
        release_reviews(db, tmp_path / 'release')
    except ValueError as error:
        assert 'release rejected' in str(error)
    else:
        raise AssertionError('Production release unexpectedly passed without source census')
    assert not (tmp_path / 'release').exists()


def test_census_is_hash_path_count_and_field_bound_to_database_and_release(tmp_path, monkeypatch):
    source, db = make_source_and_db(tmp_path)
    monkeypatch.setattr(quality_module, 'BASELINE', tiny_baseline())
    monkeypatch.setattr(audit_module, 'BASELINE', tiny_baseline())
    audit_path = tmp_path / 'source_audit.json'
    report = write_independent_audit(source, audit_path)
    certified = quality(db, source_audit=audit_path, full_integrity=True)
    assert certified['raw_review_release_ready']
    assert certified['independent_source_audit']['passed']
    assert certified['independent_source_audit']['actual_source_sha256'] == report['sha256']
    assert certified['independent_source_audit']['sha256']
    release_path = tmp_path / 'release'
    manifest = release_reviews(db, release_path, source_audit=audit_path)
    assert manifest['source_audit']['sha256'] == certified['independent_source_audit']['sha256']
    assert (release_path / 'source_audit.json').read_bytes() == audit_path.read_bytes()
    delivered = json.loads((release_path / 'quality.json').read_text(encoding='utf-8'))
    assert delivered['raw_review_release_ready']
    assert delivered['independent_source_audit']['passed']


def test_sample_census_cannot_be_promoted_even_when_counts_match(tmp_path, monkeypatch):
    source, db = make_source_and_db(tmp_path)
    monkeypatch.setattr(quality_module, 'BASELINE', tiny_baseline())
    monkeypatch.setattr(audit_module, 'BASELINE', tiny_baseline())
    audit_path = tmp_path / 'source_audit.json'
    report = write_independent_audit(source, audit_path)
    report['sample_only'] = True
    audit_path.write_text(json.dumps(report), encoding='utf-8')
    result = quality(db, source_audit=audit_path)
    assert not result['raw_review_release_ready']
    assert not result['independent_source_audit']['passed']
    assert any('sample census' in error for error in result['independent_source_audit']['errors'])


def test_changed_file_after_audit_is_rejected(tmp_path, monkeypatch):
    source, db = make_source_and_db(tmp_path)
    monkeypatch.setattr(quality_module, 'BASELINE', tiny_baseline())
    monkeypatch.setattr(audit_module, 'BASELINE', tiny_baseline())
    audit_path = tmp_path / 'source_audit.json'
    write_independent_audit(source, audit_path)
    source.write_bytes(source.read_bytes() + b'changed')
    result = quality(db, source_audit=audit_path)
    assert not result['raw_review_release_ready']
    assert any('byte length' in error or 'SHA-256' in error for error in result['independent_source_audit']['errors'])


def test_forged_ready_census_with_duplicate_fields_is_rejected(tmp_path, monkeypatch):
    source, db = make_source_and_db(tmp_path)
    monkeypatch.setattr(quality_module, 'BASELINE', tiny_baseline())
    monkeypatch.setattr(audit_module, 'BASELINE', tiny_baseline())
    audit_path = tmp_path / 'source_audit.json'
    report = write_independent_audit(source, audit_path)
    report['field_counts']['review/score'] -= 1
    audit_path.write_text(json.dumps(report), encoding='utf-8')
    result = quality(db, source_audit=audit_path)
    assert not result['raw_review_release_ready']
    assert any('field counts' in error for error in result['independent_source_audit']['errors'])


def test_forged_ready_census_with_wrong_registered_hash_or_path_is_rejected(tmp_path, monkeypatch):
    source, db = make_source_and_db(tmp_path)
    monkeypatch.setattr(quality_module, 'BASELINE', tiny_baseline())
    monkeypatch.setattr(audit_module, 'BASELINE', tiny_baseline())
    audit_path = tmp_path / 'source_audit.json'
    report = write_independent_audit(source, audit_path)
    report['sha256'] = '0' * 64
    audit_path.write_text(json.dumps(report), encoding='utf-8')
    result = quality(db, source_audit=audit_path)
    assert not result['raw_review_release_ready']
    assert any('SHA-256 differs from the database source identity' in error for error in result['independent_source_audit']['errors'])
