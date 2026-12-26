from io import BytesIO
import hashlib
import json
import sqlite3

import pytest

from scripts.audit_snap_2006 import fields, records
from scripts.integrate_snap_2006 import integrate


def test_record_offsets_and_fields():
    raw = (b'header\n\nId:   1\nASIN: B000000001\n  title: Example\n'
           b'  group: DVD\n  reviews: total: 0\n\n'
           b'Id:   2\nASIN: B000000002\n  discontinued product\n')
    rows = list(records(BytesIO(raw)))
    assert len(rows) == 2
    for start, end, block in rows:
        assert raw[start:end] == block
    assert fields(rows[0][2]) == {'id': '1', 'asin': 'B000000001', 'title': 'Example', 'group': 'DVD'}
    assert fields(rows[1][2])['discontinued'] is True


def test_review_lines_do_not_create_product_fields():
    raw = b'Id: 3\nASIN: B000000003\n  reviews: total: 1\n  title: unrelated\n'
    assert fields(raw) == {'id': '3', 'asin': 'B000000003'}


def test_integration_is_idempotent_and_rejects_changed_input(tmp_path):
    warehouse = tmp_path / 'warehouse.sqlite'
    raw = tmp_path / 'source.gz'
    matches = tmp_path / 'matches.jsonl'
    raw.write_bytes(b'source archive')
    source_hash = hashlib.sha256(raw.read_bytes()).hexdigest()
    item = {'product_id': 'B000000001', 'source_sha256': source_hash, 'source_record_id': '1',
            'title': 'Example', 'group': 'DVD', 'discontinued': False, 'uncompressed_start': 0,
            'uncompressed_end': 20, 'raw_record_sha256': 'a' * 64, 'source_url': 'https://example.org/data',
            'match_basis': 'exact_asin'}
    matches.write_text(json.dumps(item) + '\n', encoding='utf-8')
    summary = {'source_sha256': source_hash, 'source_bytes': raw.stat().st_size,
               'output_sha256': hashlib.sha256(matches.read_bytes()).hexdigest(), 'gzip_crc_verified': True,
               'counts': {'matched_records': 1}, 'newly_matched_products': 1}
    with sqlite3.connect(warehouse) as db:
        db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY)')
        db.execute("INSERT INTO product VALUES ('B000000001')")
    assert integrate(warehouse, raw, matches, summary)['inserted'] == 1
    assert integrate(warehouse, raw, matches, summary)['inserted'] == 0
    matches.write_text('{}\n', encoding='utf-8')
    with pytest.raises(ValueError, match='Match file'):
        integrate(warehouse, raw, matches, summary)
