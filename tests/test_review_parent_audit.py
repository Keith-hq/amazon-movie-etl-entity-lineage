import gzip
import hashlib
import json
import sqlite3
from unittest.mock import patch

from scripts import audit_review_parent_links as audit
from scripts import integrate_review_parent_links as importer


def write_source(path, rows):
    with gzip.open(path, 'wb') as stream:
        for row in rows:
            stream.write(json.dumps(row).encode() + b'\n')
    manifest = {'url': 'https://example.invalid/source', 'bytes': path.stat().st_size,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'gzip_crc_verified': True}
    path.with_name(path.name + '.manifest.json').write_text(json.dumps(manifest), encoding='utf-8')


def test_review_links_preserve_conflicts_and_missing_metadata(tmp_path):
    reviews, metadata = tmp_path / 'reviews.gz', tmp_path / 'meta.gz'
    write_source(reviews, [{'asin': 'A', 'parent_asin': 'P1'}, {'asin': 'A', 'parent_asin': 'P1'},
                           {'asin': 'A', 'parent_asin': 'P2'}, {'asin': 'B', 'parent_asin': 'P3'},
                           {'asin': 'C', 'parent_asin': 'P1'}])
    write_source(metadata, [{'parent_asin': 'P1', 'title': 'Parent title'}, {'parent_asin': 'P2'}])
    inventory = tmp_path / 'inventory.csv'
    inventory.write_text('product_id,crawl_status\nA,not_collected\nB,not_collected\nC,not_collected\n', encoding='utf-8')
    database = tmp_path / 'warehouse.sqlite'
    with sqlite3.connect(database) as db:
        db.executescript('CREATE TABLE sup_historical_record(product_id); CREATE TABLE sup_inventory_candidate(product_id);'
                         'CREATE TABLE sup_snap_2006_product(product_id, title); INSERT INTO sup_historical_record VALUES (\'C\');')
    output = tmp_path / 'output'
    with patch.multiple(audit, REVIEWS=reviews, META=metadata, DB=database, INVENTORY=inventory, OUT=output):
        audit.main()
    result = json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    links = [json.loads(line) for line in (output / 'parent_links.jsonl').read_text(encoding='utf-8').splitlines()]
    assert (result['target_products'], result['products_with_review_link'], result['products_with_parent_metadata']) == (2, 2, 1)
    assert result['products_with_parent_title'] == 1
    assert result['products_with_multiple_parents'] == 1
    assert [(x['product_id'], x['parent_asin'], x['review_count']) for x in links] == [('A', 'P1', 2), ('A', 'P2', 1), ('B', 'P3', 1)]
    assert links[0]['review_line'] == 1
    assert links[-1]['metadata_records'] == []


def test_import_is_idempotent_and_rejects_conflicting_existing_records(tmp_path):
    reviews, metadata = tmp_path / 'reviews', tmp_path / 'meta'
    reviews.write_bytes(b'reviews')
    metadata.write_bytes(b'metadata')
    database = tmp_path / 'warehouse.sqlite'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY)')
        db.execute('INSERT INTO product VALUES (?)', ('A',))
    links = tmp_path / 'links.jsonl'
    item = {'product_id': 'A', 'parent_asin': 'P', 'review_count': 2, 'review_line': 1,
            'review_start': 0, 'review_end': 20, 'review_raw_sha256': 'a' * 64,
            'metadata_records': [{'line': 1, 'start': 0, 'end': 25, 'raw_sha256': 'b' * 64,
                                  'record': {'parent_asin': 'P', 'title': 'A parent'}}]}
    links.write_text(json.dumps(item) + '\n', encoding='utf-8')
    summary = {'review_sha256': audit.sha(reviews), 'metadata_sha256': audit.sha(metadata),
               'output_sha256': audit.sha(links), 'review_url': 'https://example.invalid/reviews',
               'metadata_url': 'https://example.invalid/meta', 'distinct_product_parent_pairs': 1}
    first = importer.integrate(database, reviews, metadata, links, summary)
    second = importer.integrate(database, reviews, metadata, links, summary)
    assert (first['inserted_links'], first['inserted_metadata']) == (1, 1)
    assert (second['inserted_links'], second['inserted_metadata']) == (0, 0)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM sup_review_parent_lineage').fetchone()[0] == 1
        db.execute('UPDATE sup_review_parent_link SET review_count=3')
    import pytest
    with pytest.raises(ValueError, match='Conflicting review link'):
        importer.integrate(database, reviews, metadata, links, summary)
