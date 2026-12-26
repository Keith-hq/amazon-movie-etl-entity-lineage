"""Finalization guards run only against temporary synthetic warehouses."""
import gzip
import hashlib
import json
import sqlite3
import os
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from amazon_etl import quality as quality_module, source_audit as census_module
from amazon_etl.__main__ import init
from amazon_etl.entities import integrate
from amazon_etl.ingest import ingest
from scripts import finalize_production as finalizer


@pytest.fixture
def warehouse(tmp_path):
    source = tmp_path / "reviews.gz"
    source.write_bytes(gzip.compress(
        b"product/productId: B000000001\nreview/userId: U1\nreview/profileName: Name\n"
        b"review/helpfulness: 0/0\nreview/score: 5.0\nreview/time: 1000000000\n"
        b"review/summary: Summary\nreview/text: Text\n\n", mtime=0))
    db = tmp_path / "warehouse #1.sqlite"
    ingest(source, db)
    init(db)
    return source, db


def evidence_row(tmp_path, **updates):
    snapshot = tmp_path / "snapshot.txt"
    snapshot.write_bytes(b"synthetic regression bytes, never production evidence")
    row = dict(source_id="test:source", source_kind="imdb_dataset", url="https://example.invalid/source",
               snapshot_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(), snapshot_path=str(snapshot),
               acquired_at="2026-10-26T00:00:00+00:00", product_id="B000000001",
               classification="movie", title="Test Work", year=2000, imdb_id="tt1234567",
               directors=[dict(name="Test Director", external_id="nm1234567")])
    row.update(updates)
    return row


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def add_entities(db, tmp_path):
    integrate(db, write_rows(tmp_path / "entities.jsonl", [evidence_row(tmp_path)]))


def test_all_seven_queries_have_valid_bindings(warehouse, tmp_path):
    _, db = warehouse
    add_entities(db, tmp_path)
    result = finalizer.run_queries(db)
    assert result["passed"]
    assert len(result["queries"]) == 7
    assert all(result["queries"][i]["row_count"] for i in (0, 1, 3, 4, 5, 6))
    assert result["queries"][6]["sample"][0]["source_review_id"] == result["bindings"]["source_review_id"]


def test_queries_do_not_create_missing_database(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        finalizer.run_queries(missing)
    assert not missing.exists()


def test_saved_verification_requires_fresh_bound_success(warehouse, tmp_path, monkeypatch):
    config = configured_fixture(warehouse, tmp_path, monkeypatch)
    reports = tmp_path / 'production'
    reports.mkdir()
    source, db = warehouse
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    audit_hash = hashlib.sha256(Path(config['source_audit']).read_bytes()).hexdigest()
    names = ('sqlite_integrity','foreign_keys','mapping_consistent','no_cross_product_dedup',
             'no_orphan_canonical_review','independent_source_census')
    values = dict(raw_roundtrip=dict(passed=True,db=str(db),source_sha256=digest),
                  quality=dict(raw_review_release_ready=True,db=str(db),scope='production_full_corpus',
                               generated_at=datetime.now(timezone.utc).isoformat(),
                               checks=[dict(name=n,passed=True) for n in names],
                               independent_source_audit=dict(sha256=audit_hash),
                               source_files=[dict(sha256=digest)]),
                  entity_audit=dict(passed=True))
    for name, value in values.items():
        (reports / (name+'.json')).write_text(json.dumps(value),encoding='utf-8')
    assert finalizer.saved_verification(config)['entity_audit']['passed']
    wal = Path(str(db)+'-wal')
    wal.write_bytes(b'pending write')
    with pytest.raises(ValueError,match='WAL'):
        finalizer.saved_verification(config)
    wal.write_bytes(b'')
    old = db.stat()
    os.utime(db,(old.st_atime,old.st_mtime+60))
    with pytest.raises(ValueError,match='changed'):
        finalizer.saved_verification(config)
    os.utime(db,(old.st_atime,old.st_mtime))
    values['quality']['checks'][0]['passed']=False
    (reports/'quality.json').write_text(json.dumps(values['quality']),encoding='utf-8')
    with pytest.raises(ValueError,match='incomplete or failed'):
        finalizer.saved_verification(config)


def test_query_file_cannot_modify_database(warehouse, tmp_path, monkeypatch):
    _, db = warehouse
    add_entities(db, tmp_path)
    (tmp_path / "sql").mkdir()
    (tmp_path / "sql/queries.sql").write_text("DELETE FROM product;", encoding="utf-8")
    monkeypatch.setattr(finalizer, "ROOT", tmp_path)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        finalizer.run_queries(db)
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM product").fetchone()[0] == 1


def test_real_evidence_filters_unknown_products(tmp_path):
    row = evidence_row(tmp_path)
    other = dict(row, product_id="B000000002", snapshot_path="missing-outside-inventory")
    path = write_rows(tmp_path / "evidence.jsonl", [row, other])
    accepted, membership = finalizer.prepare_real_evidence(path, {"B000000001"})
    assert accepted == [row]
    assert membership["excluded_products"] == ["B000000002"]
    assert membership["accepted_products"] == 1


@pytest.mark.parametrize("updates", [dict(synthetic=True), dict(source_kind="synthetic_fixture"),
                                    dict(source_kind="unverified_feed"), dict(snapshot_sha256="a" * 64),
                                    dict(acquired_at="2026-10-26T00:00:00")])
def test_real_evidence_rejects_bad_provenance_and_bytes(tmp_path, updates):
    path = write_rows(tmp_path / "evidence.jsonl", [evidence_row(tmp_path, **updates)])
    with pytest.raises(ValueError):
        finalizer.prepare_real_evidence(path, {"B000000001"})


def configured_fixture(warehouse, tmp_path, monkeypatch):
    source, db = warehouse
    baseline = dict(reviews=1, products=1, users=1)
    monkeypatch.setattr(finalizer, "BASELINE", baseline)
    monkeypatch.setattr(quality_module, "BASELINE", baseline)
    monkeypatch.setattr(census_module, "BASELINE", baseline)
    audit_path = tmp_path / "source_audit.json"
    assert census_module.audit_source(source, audit_path)["certification_ready"]
    metadata = tmp_path / "metadata.gz"
    metadata.write_bytes(gzip.compress(b"{}\n", mtime=0))
    config = dict(source=str(source), db=str(db), source_audit=str(audit_path), ucsd_source=str(metadata),
                  metadata=str(tmp_path / "metadata/normalized.jsonl"), reports=str(tmp_path / "production"),
                  data_root=str(tmp_path), rule_version="1.0.0")
    monkeypatch.setattr(finalizer, "ROOT", tmp_path)
    return config


def test_preflight_binds_actual_source_to_independent_census(warehouse, tmp_path, monkeypatch):
    config = configured_fixture(warehouse, tmp_path, monkeypatch)
    assert finalizer.preflight(config, "verify")["passed"]
    audit_path = tmp_path / "source_audit.json"
    census = json.loads(audit_path.read_text(encoding="utf-8"))
    census["sha256"] = "0" * 64
    audit_path.write_text(json.dumps(census), encoding="utf-8")
    mutate = Mock()
    monkeypatch.setattr(finalizer, "init", mutate)
    with pytest.raises(ValueError, match="Independent source preflight failed"):
        finalizer.run(config, "integrate")
    mutate.assert_not_called()
    assert not (tmp_path / "production").exists()


def test_invalid_real_evidence_fails_before_first_write(warehouse, tmp_path, monkeypatch):
    config = configured_fixture(warehouse, tmp_path, monkeypatch)
    write_rows(tmp_path / "reports/real_evidence/normalized.real_evidence.jsonl",
               [evidence_row(tmp_path, synthetic=True)])
    mutate = Mock()
    monkeypatch.setattr(finalizer, "init", mutate)
    with pytest.raises(ValueError, match="synthetic"):
        finalizer.run(config, "integrate")
    mutate.assert_not_called()
    assert not (tmp_path / "production").exists()


def test_metadata_output_cannot_overwrite_input(warehouse, tmp_path, monkeypatch):
    config = configured_fixture(warehouse, tmp_path, monkeypatch)
    write_rows(tmp_path / "reports/real_evidence/normalized.real_evidence.jsonl", [evidence_row(tmp_path)])
    config["metadata"] = config["db"]
    with pytest.raises(ValueError, match="overwrite"):
        finalizer.preflight(config, "integrate")


def test_pilot_unknown_inventory_fails_before_first_write(warehouse, tmp_path, monkeypatch):
    config = configured_fixture(warehouse, tmp_path, monkeypatch)
    write_rows(tmp_path / "reports/real_evidence/normalized.real_evidence.jsonl", [evidence_row(tmp_path)])
    monkeypatch.setattr(finalizer, "audit_source", lambda *args, **kwargs: dict(passed=True, product_ids=["B000000002"]))
    mutate = Mock()
    monkeypatch.setattr(finalizer, "init", mutate)
    with pytest.raises(ValueError, match="Pilot crawl contains products absent"):
        finalizer.run(config, "integrate")
    mutate.assert_not_called()
