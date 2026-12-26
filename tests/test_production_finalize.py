import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/finalize_production.py"
SPEC = importlib.util.spec_from_file_location("production_finalize", SCRIPT)
finalize = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(finalize)


@pytest.fixture
def evidence(tmp_path):
    snapshot = tmp_path / "source.json"
    snapshot.write_bytes(b'{"asin":"B000000001"}')
    row = dict(product_id="B000000001", source_kind="ucsd_amazon_metadata",
               source_id="source:1", url="https://example.org/source", snapshot_path=str(snapshot),
               snapshot_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),
               acquired_at="2026-10-26T00:00:00+00:00")
    path = tmp_path / "evidence.jsonl"
    return path, row


def prepare(evidence, **changes):
    path, row = evidence
    row.update(changes)
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return finalize.prepare_real_evidence(path, {"B000000001"})


def test_verified_evidence_is_bound_to_existing_product(evidence):
    accepted, membership = prepare(evidence)
    assert len(accepted) == membership["accepted_rows"] == 1
    assert membership["accepted_products"] == 1
    assert membership["excluded_products"] == []


@pytest.mark.parametrize("changes", [
    {"synthetic": True}, {"source_kind": "synthetic_fixture"},
    {"snapshot_sha256": "0" * 64}, {"acquired_at": "2026-10-26T00:00:00"},
    {"source_id": ""},
])
def test_invalid_provenance_fails_before_integration(evidence, changes):
    with pytest.raises(ValueError):
        prepare(evidence, **changes)


def test_out_of_inventory_evidence_cannot_seed_products(evidence):
    path, row = evidence
    missing = dict(row, product_id="B000000002", snapshot_path="missing.json")
    path.write_text(json.dumps(row) + "\n" + json.dumps(missing) + "\n", encoding="utf-8")
    accepted, membership = finalize.prepare_real_evidence(path, {row["product_id"]})
    assert accepted == [row]
    assert membership["excluded_products"] == ["B000000002"]


def test_multiple_evidence_feeds_are_all_validated_before_writes(evidence, tmp_path):
    first, row = evidence
    second = tmp_path / 'catalog.jsonl'
    first.write_text(json.dumps(row) + '\n', encoding='utf8')
    other = dict(row, source_id='source:catalog')
    second.write_text(json.dumps(other) + '\n', encoding='utf8')
    accepted, membership = finalize.prepare_real_evidence([first, second], {row['product_id']})
    assert {item['source_id'] for item in accepted} == {'source:1', 'source:catalog'}
    assert membership['accepted_rows'] == 2
    assert membership['accepted_products'] == 1
    other['snapshot_sha256'] = '0' * 64
    second.write_text(json.dumps(other) + '\n', encoding='utf8')
    with pytest.raises(ValueError, match='snapshot changed'):
        finalize.prepare_real_evidence([first, second], {row['product_id']})


def test_failed_preflight_cannot_initialize_or_create_reports(tmp_path):
    reports = tmp_path / "reports"
    with patch.object(finalize, "preflight", side_effect=ValueError("invalid evidence")), \
            patch.object(finalize, "init") as initialize:
        with pytest.raises(ValueError, match="invalid evidence"):
            finalize.run({"reports": str(reports)}, "integrate")
    initialize.assert_not_called()
    assert not reports.exists()


def test_sql_acceptance_cannot_create_missing_database(tmp_path):
    db = tmp_path / "missing.sqlite"
    with pytest.raises(Exception):
        finalize.run_queries(db)
    assert not db.exists()
