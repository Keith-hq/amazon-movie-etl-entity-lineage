"""Unit tests for the page-acquisition helpers (no network)."""
import importlib.util
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


acquire = load('acquire_missing_products', 'acquire_missing_products.py')
integrate = load('integrate_page_products', 'integrate_page_products.py')


def test_compute_target_skips_covered_and_success(tmp_path):
    db = tmp_path / 'warehouse.sqlite'
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE product (product_id TEXT PRIMARY KEY, crawl_status TEXT)')
    con.execute('CREATE TABLE sup_historical_record (product_id TEXT)')
    con.executemany('INSERT INTO product VALUES (?,?)', [
        ('B000000001', 'not_collected'),
        ('B000000002', 'not_collected'),
        ('B000000003', 'success'),
    ])
    con.execute("INSERT INTO sup_historical_record VALUES ('B000000001')")
    con.commit()
    con.close()
    assert acquire.compute_target(db) == ['B000000002']


def test_latest_outcomes_prefers_success():
    rows = [
        {'product_id': 'A', 'crawl_status': 'blocked', 'crawl_reason': 'x'},
        {'product_id': 'A', 'crawl_status': 'success', 'crawl_reason': 'y'},
        {'product_id': 'B', 'crawl_status': 'not_found', 'crawl_reason': 'z'},
    ]
    latest = integrate.latest_outcomes(rows)
    assert latest['A']['crawl_status'] == 'success'
    assert latest['B']['crawl_status'] == 'not_found'


def test_flatten_exposes_title_and_detail_fields():
    parsed = {
        'title': 'Example DVD',
        'classification': 'movie',
        'cast': [{'name': 'Actor One'}],
        'evidence': {'details': {'Director': 'Jane Doe'}, 'breadcrumbs': 'Movies & TV'},
    }
    fields = integrate.flatten(parsed)
    assert fields['title'] == 'Example DVD'
    assert fields['detail.Director'] == 'Jane Doe'
    assert fields['evidence.breadcrumbs'] == 'Movies & TV'
