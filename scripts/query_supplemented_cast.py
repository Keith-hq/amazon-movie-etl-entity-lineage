"""Query selected warehouse cast together with the separate IMDb supplement.

Both SQLite databases are opened read-only. The supplement is a separate source
of work-person assertions and is not part of the existing PDI production run.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
SUPPLEMENT = ROOT / 'reports/ucsd2023_20261214/imdb_credit_supplement.sqlite'


def open_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(path)
    connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA query_only=ON')
    return connection


def query(warehouse_path: Path, supplement_path: Path, *, movie_id: str | None = None,
          imdb_id: str | None = None) -> dict:
    if bool(movie_id) == bool(imdb_id):
        raise ValueError('Specify exactly one movie ID or IMDb ID')
    with closing(open_readonly(warehouse_path)) as warehouse, closing(open_readonly(supplement_path)) as supplement:
        if movie_id:
            works = warehouse.execute('SELECT movie_id,imdb_id,title FROM movie WHERE movie_id=?', (movie_id,)).fetchall()
        else:
            works = warehouse.execute('SELECT movie_id,imdb_id,title FROM movie WHERE imdb_id=?', (imdb_id,)).fetchall()
        if len(works) != 1:
            raise ValueError(f'Expected exactly one warehouse work, found {len(works)}')
        work = dict(works[0])
        movie_id = work['movie_id']
        selected = warehouse.execute('''
            SELECT selected_assertion_id FROM field_selection
            WHERE entity_type='movie' AND entity_id=? AND field_name='cast'
              AND is_current=1 AND selected_assertion_id IS NOT NULL
        ''', (movie_id,)).fetchall()
        people: dict[str, dict] = {}
        for selected_row in selected:
            assertion = warehouse.execute('''
                SELECT a.*,s.source_id,s.source_kind,s.url,s.snapshot_sha256,s.record_locator,s.is_current
                FROM field_assertion a JOIN source_record s USING(source_record_id)
                WHERE a.assertion_id=? AND a.stage='normalized'
            ''', (selected_row['selected_assertion_id'],)).fetchone()
            if not assertion or not assertion['is_current']:
                continue
            person_id = json.loads(assertion['normalized_value'])
            relation = warehouse.execute('''
                SELECT p.person_id,p.external_id,p.canonical_name,mp.billing_order
                FROM movie_person mp JOIN person p USING(person_id)
                WHERE mp.movie_id=? AND mp.person_id=? AND mp.role='cast'
                  AND mp.source_record_id=? AND mp.rule_version=?
            ''', (movie_id, person_id, assertion['source_record_id'], assertion['rule_version'])).fetchone()
            if not relation:
                continue
            key = relation['external_id'] or relation['person_id']
            actor = people.setdefault(key, {
                'person_id': relation['person_id'], 'imdb_person_id': relation['external_id'],
                'name': relation['canonical_name'], 'role': 'cast', 'sources': [],
            })
            parents = warehouse.execute('''
                SELECT a.field_locator,a.operation,a.raw_value,s.source_kind,s.url,
                       s.snapshot_sha256,s.record_locator
                FROM assertion_edge e JOIN field_assertion a ON e.parent_assertion_id=a.assertion_id
                JOIN source_record s ON a.source_record_id=s.source_record_id
                WHERE e.child_assertion_id=?
            ''', (assertion['assertion_id'],)).fetchall()
            actor['sources'].append({
                'origin': 'warehouse_current_selection', 'billing_order': relation['billing_order'],
                'assertion_id': assertion['assertion_id'], 'source_id': assertion['source_id'],
                'source_kind': assertion['source_kind'], 'url': assertion['url'],
                'snapshot_sha256': assertion['snapshot_sha256'], 'record_locator': assertion['record_locator'],
                'field_locator': assertion['field_locator'], 'parents': [dict(row) for row in parents],
            })
        supplement_work = supplement.execute('SELECT imdb_id FROM existing_work WHERE movie_id=?', (movie_id,)).fetchone()
        if supplement_work and supplement_work['imdb_id'] != work['imdb_id']:
            raise ValueError('Supplement IMDb work ID does not match current warehouse')
        for credit in supplement.execute('SELECT * FROM credit_lineage WHERE movie_id=?', (movie_id,)):
            key = credit['person_id']
            actor = people.setdefault(key, {
                'person_id': None, 'imdb_person_id': key, 'name': credit['canonical_name'],
                'role': 'cast', 'sources': [],
            })
            actor['sources'].append({
                'origin': 'independent_imdb_credit_supplement', 'billing_order': credit['billing_order'],
                'person_source': {'url': credit['person_url'], 'file_sha256': credit['person_file_sha256'],
                                  'line': credit['person_line'], 'row_sha256': credit['person_row_sha256'],
                                  'raw_tsv': credit['person_raw_tsv']},
                'credit_source': {'url': credit['credit_url'], 'file_sha256': credit['credit_file_sha256'],
                                  'line': credit['credit_line'], 'row_sha256': credit['credit_row_sha256'],
                                  'raw_tsv': credit['credit_raw_tsv']},
                'discovery_product_id': credit['discovered_via_product_id'],
            })
        return {
            'work': work, 'warehouse': str(warehouse_path.resolve()),
            'supplement': str(supplement_path.resolve()),
            'scope': 'Warehouse current selections plus independent IMDb credit supplement; supplement is not integrated into the PDI production warehouse.',
            'cast': sorted(people.values(), key=lambda actor: (actor['name'] or '', actor['imdb_person_id'] or '')),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--movie-id', help='Existing warehouse movie ID')
    selection.add_argument('--imdb-id', help='Existing IMDb title ID')
    parser.add_argument('--db', type=Path, default=WAREHOUSE)
    parser.add_argument('--supplement', type=Path, default=SUPPLEMENT)
    args = parser.parse_args()
    print(json.dumps(query(args.db, args.supplement, movie_id=args.movie_id, imdb_id=args.imdb_id), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
