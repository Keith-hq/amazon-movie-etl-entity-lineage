"""Reproduce isolated real-entity acceptance without touching the review warehouse.

The product inventory here proves only that 29 source-evidenced ASINs can be
integrated. It is deliberately not a full review warehouse or human evaluation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amazon_etl.entities import audit_entities, canonical, impact, integrate, query_lineage
from amazon_etl.ingest import connect, initialize


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def entity_state(db_path):
    """Hash business facts; run log and edition refresh time are operational."""
    tables = ('product', 'movie', 'person', 'product_movie', 'movie_person',
              'product_edition', 'movie_genre', 'movie_release', 'source_record',
              'source_integration', 'movie_identity', 'movie_identity_evidence',
              'person_alias', 'field_assertion', 'assertion_edge',
              'field_selection', 'merge_decision', 'entity_quality_issue')
    result = {}
    with sqlite3.connect(db_path) as db:
        for table in tables:
            columns = [r[1] for r in db.execute(f'PRAGMA table_info({table})')]
            columns = [c for c in columns if not (table == 'product_edition' and c == 'updated_at')]
            rows = db.execute(f'SELECT {",".join(columns)} FROM {table}').fetchall()
            encoded = '\n'.join(sorted(canonical(r) for r in rows)).encode('utf-8')
            result[table] = {'rows': len(rows), 'sha256': hashlib.sha256(encoded).hexdigest()}
    return result


def verify(input_path: Path, db_path: Path, report_path: Path):
    if db_path.exists():
        raise FileExistsError(f'Refusing to overwrite acceptance database: {db_path}')
    rows = [json.loads(line) for line in input_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    products = sorted({r['product_id'] for r in rows})
    if len(rows) != 58 or len(products) != 29:
        raise ValueError('Expected the reviewed 58 records / 29 products real evidence input')
    queue_info = {}
    labelled_rows = 0
    for kind in ('movie', 'person'):
        queue_path = input_path.parent / f'{kind}_evaluation_queue.jsonl'
        queue = [json.loads(line) for line in queue_path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if len(queue) < 100:
            raise ValueError(f'{kind} evaluation queue contains fewer than 100 pairs')
        for item in queue:
            if item.get('split') != 'evaluation' or item.get('annotation_origin') != 'unlabelled' or item.get('review_status') != 'pending_human_annotation':
                raise ValueError(f'{kind} evaluation queue contains misattributed annotation provenance')
            if item.get('label') is not None or item.get('annotator') is not None or item.get('annotated_at') is not None or item.get('evidence') is not None:
                labelled_rows += 1
        queue_info[kind] = {'path':str(queue_path.resolve()), 'rows':len(queue), 'labelled_rows':labelled_rows}
    for row in rows:
        if row.get('verification_origin') != 'agent_verified' or row.get('human_annotation') is not False:
            raise ValueError('Evidence must keep truthful machine review provenance')
        if sha(row['snapshot_path']) != row['snapshot_sha256']:
            raise ValueError(f'Source snapshot mismatch: {row["source_id"]}')
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as db:
        initialize(db)
        db.executemany('INSERT INTO product(product_id,crawl_status,crawl_reason) VALUES (?, ?, ?)',
                       [(p, 'not_collected', 'Isolated real entity-evidence acceptance inventory; no reviews are loaded.') for p in products])
    first = integrate(db_path, input_path)
    before = entity_state(db_path)
    second = integrate(db_path, input_path)
    after = entity_state(db_path)
    audit = audit_entities(db_path)
    checks = {'input_snapshots_sha256': True, 'idempotent_business_state': before == after,
              'replay_changes_zero': all(second[k] == 0 for k in ('inserted_count','updated_count','quarantined_count','merged_count')),
              'entity_audit': audit['passed'], 'human_queues_unlabelled': labelled_rows == 0}
    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        checks['isolated_no_review_rows'] = db.execute('SELECT COUNT(*) FROM review').fetchone()[0] == 0
        checks['no_synthetic_sources'] = db.execute("SELECT COUNT(*) FROM source_record WHERE source_kind='synthetic_fixture'").fetchone()[0] == 0
        checks['sqlite_integrity'] = [r[0] for r in db.execute('PRAGMA integrity_check')] == ['ok']
        movie = db.execute('SELECT movie_id FROM current_product_movie GROUP BY movie_id ORDER BY COUNT(DISTINCT product_id) DESC,movie_id LIMIT 1').fetchone()[0]
        person = db.execute("SELECT person_id FROM current_movie_person WHERE role='director' ORDER BY person_id LIMIT 1").fetchone()[0]
        bindings = {'movie_id': movie, 'person_id': person, 'field_name': 'title',
                    'product_id': products[0], 'source_review_id': '__no_reviews_in_isolated_entity_acceptance__'}
        queries = []
        sql = (Path(__file__).resolve().parents[1] / 'sql/queries.sql').read_text(encoding='utf-8')
        # SQL comments may contain semicolons; remove them before splitting.
        statements = '\n'.join(line for line in sql.splitlines() if not line.lstrip().startswith('--')).split(';')
        for number, query in enumerate((q.strip() for q in statements if q.strip()), 1):
            found = [dict(r) for r in db.execute(query, bindings)]
            queries.append({'query_number': number, 'executed': True, 'row_count': len(found), 'sample': found[:3],
                            'empty_result_reason': 'No reviews are loaded into this isolated entity database.' if number in (5,6,7) and not found else None})
        checks['seven_sql_queries_execute'] = len(queries) == 7
        checks['cross_asin_same_work'] = queries[0]['row_count'] >= 2
        checks['director_filmography_present'] = queries[1]['row_count'] >= 1
        selected = db.execute("SELECT fs.entity_type,fs.entity_id,fs.field_name,fs.selected_assertion_id FROM field_selection fs WHERE fs.is_current=1 AND fs.selected_assertion_id IS NOT NULL AND fs.field_name='directors' ORDER BY fs.entity_id LIMIT 1").fetchone()
        lineage = query_lineage(db_path, selected['entity_type'], selected['entity_id'], selected['field_name'])
        parents = [dict(r) for r in db.execute('''
          SELECT e.operation,a.assertion_id,a.source_record_id,s.source_kind,s.url,s.record_locator,s.snapshot_sha256
          FROM assertion_edge e JOIN field_assertion a ON a.assertion_id=e.parent_assertion_id
          JOIN source_record s USING(source_record_id) WHERE e.child_assertion_id=? ORDER BY s.url
        ''', (selected['selected_assertion_id'],))]
        dependency_urls = {p['url'] for p in parents if p['operation'] == 'cross_source_identity_resolution'}
        checks['crew_name_additional_lineage_parents'] = {'https://datasets.imdbws.com/title.crew.tsv.gz','https://datasets.imdbws.com/name.basics.tsv.gz'}.issubset(dependency_urls)
        dependency_impact = []
        for parent in parents:
            if parent['operation'] == 'cross_source_identity_resolution':
                affected = impact(db_path, parent['source_record_id'])
                dependency_impact.append({'source_record_id': parent['source_record_id'], 'url': parent['url'],
                                          'affected_fields': affected, 'selected_director_reachable': any(
                                              a['entity_type'] == 'movie' and a['entity_id'] == selected['entity_id'] and
                                              a['field_name'] == 'directors' and a['currently_selected'] == 1 for a in affected)})
        checks['dependency_impact_reaches_current_director'] = all(x['selected_director_reachable'] for x in dependency_impact)
        counts = {table: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in ('product','movie','person','current_product_movie','current_movie_person','review')}
        counts['persons_with_external_id'] = db.execute('SELECT COUNT(*) FROM person WHERE external_id IS NOT NULL').fetchone()[0]
        counts['unresolved_persons'] = db.execute('SELECT COUNT(*) FROM person WHERE external_id IS NULL').fetchone()[0]
        checks['year_only_dates_not_fabricated'] = db.execute("SELECT COUNT(*) FROM movie WHERE release_year IS NOT NULL AND release_precision='year' AND release_date IS NULL").fetchone()[0] == counts['movie']
    report = {'verified_at':datetime.now(timezone.utc).isoformat(),'passed':all(checks.values()),'scope':'Isolated real UCSD/IMDb entity evidence only; not full review ingestion, population accuracy or human acceptance.',
              'db_path':str(db_path.resolve()),'input_path':str(input_path.resolve()),'input_sha256':sha(input_path),
              'input_rows':len(rows),'source_product_count':len(products),'human_evaluation_queues':queue_info,
              'human_labelled_pairs':labelled_rows,'human_metrics':None,
              'checks':checks,'counts':counts,'first_integration':first,'replay_integration':second,
              'business_state_after_replay':after,'audit':audit,'sql_bindings':bindings,'queries':queries,
              'lineage_sample':{'entity_id':selected['entity_id'],'field_name':selected['field_name'],
                                'final_values':lineage['final_values'],'selected_assertion_id':selected['selected_assertion_id'],'parents':parents},
              'dependency_impact':dependency_impact,
              'limitations':['29 real product IDs are seeded only for isolated entity validation.','No review statistics are inferred from empty isolated review tables.','Human evaluation queues remain unlabelled.']}
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=Path('reports/real_evidence/normalized.real_evidence.jsonl'))
    parser.add_argument('--db',type=Path,default=Path('reports/real_evidence/entity_acceptance.sqlite'))
    parser.add_argument('--report',type=Path,default=Path('reports/real_evidence/entity_acceptance.json'))
    args=parser.parse_args()
    result=verify(args.input,args.db,args.report)
    print(json.dumps({k:result[k] for k in ('passed','checks','counts','input_sha256','human_labelled_pairs')},ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['passed'] else 1)
