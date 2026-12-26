import json

from amazon_etl.coverage import coverage
from amazon_etl.entities import connection, integrate
from amazon_etl.__main__ import init


def test_distinct_current_works_and_missing_full_date(tmp_path):
    path = tmp_path / 'db.sqlite'
    with connection(path) as db:
        db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY,classification TEXT)')
        db.executemany('INSERT INTO product VALUES (?,?)', [('P1','movie'),('P2','movie'),('P3','uncertain')])
    rows = [dict(source_id='page:' + p, source_kind='synthetic_fixture',
                 url='https://example.invalid/' + p, snapshot_sha256='a'*64,
                 acquired_at='2026-11-01T00:00:00+00:00', product_id=p,
                 classification='movie', title='Example', year=2000, imdb_id='tt1234567')
            for p in ('P1','P2')]
    source = tmp_path / 'input.jsonl'
    source.write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8')
    integrate(path, source)
    report = coverage(path)
    assert report['products'] == 3
    assert report['products_with_confirmed_work'] == 2
    assert report['product_identification_rate'] == 2 / 3
    assert report['identified_works'] == 1
    assert report['fields']['release_year']['source_backed'] == 1
    assert report['fields']['release_date']['missing'] == 1
    with connection(path) as db:
        db.execute("UPDATE field_assertion SET quality_status='inferred' WHERE field_name='release_year'")
    assert coverage(path)['fields']['release_year']['inferred'] == 1
    with connection(path) as db:
        db.execute('UPDATE source_record SET is_current=0')
    report = coverage(path)
    assert report['identified_works'] == 0
    assert report['fields']['title']['coverage_rate'] is None
    assert report['product_identification_rate'] == 0


def test_empty_inventory_has_no_defined_percentage(tmp_path):
    path = tmp_path / 'empty.sqlite'
    init(path)
    report = coverage(path)
    assert report['product_identification_rate'] is None
    assert not report['entity_accuracy_certified']
