"""Read-only field coverage with explicit denominators and evidence states."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

SCALARS = ('title', 'original_title', 'release_year', 'release_date',
           'release_precision', 'release_region', 'release_type', 'date_semantics', 'imdb_id')
MEMBERS = ('genres', 'directors', 'cast', 'starring')


def present(value):
    return value is not None and value != '' and value != [] and value != {}


def coverage(db_path):
    path = Path(db_path).resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        products = db.execute('SELECT COUNT(*) FROM product').fetchone()[0]
        links = list(db.execute(
            "SELECT DISTINCT product_id,movie_id FROM current_product_movie WHERE match_status='confirmed'"))
        works = {row['movie_id'] for row in links}
        identified = len({row['product_id'] for row in links})
        selected = {}
        for row in db.execute(
            "SELECT s.entity_id,s.field_name,s.normalized_value,a.quality_status,a.operation "
            "FROM field_selection s JOIN field_assertion a ON a.assertion_id=s.selected_assertion_id "
            "JOIN source_record r ON r.source_record_id=a.source_record_id "
            "WHERE s.entity_type='movie' AND s.is_current=1 AND r.is_current=1"):
            if row['entity_id'] not in works:
                continue
            try:
                value = json.loads(row['normalized_value'])
            except (TypeError, ValueError):
                value = row['normalized_value']
            if present(value):
                inferred = row['quality_status'] == 'inferred' or 'infer' in row['operation'].lower()
                selected.setdefault((row['entity_id'], row['field_name']), []).append(inferred)
        fields = {field: dict(denominator=len(works), source_backed=0, inferred=0,
                              missing=0, untraced=0) for field in SCALARS + MEMBERS}
        for row in db.execute('SELECT * FROM movie'):
            if row['movie_id'] not in works:
                continue
            for field, stats in fields.items():
                evidence = selected.get((row['movie_id'], field), [])
                exists = present(row[field]) if field in SCALARS else bool(evidence)
                if not exists:
                    state = 'missing'
                elif not evidence:
                    state = 'untraced'
                else:
                    # A field with any direct source support is counted once.
                    state = 'inferred' if all(evidence) else 'source_backed'
                stats[state] += 1
        for stats in fields.values():
            available = stats['source_backed'] + stats['inferred'] + stats['untraced']
            stats['nonmissing'] = available
            stats['coverage_rate'] = available / len(works) if works else None
        classifications = dict(db.execute('SELECT classification,COUNT(*) FROM product GROUP BY classification'))
    return dict(generated_at=datetime.now(timezone.utc).isoformat(), database=str(path),
                products=products, classified_products=classifications,
                products_with_confirmed_work=identified, identified_works=len(works),
                product_identification_rate=identified / products if products else None, fields=fields,
                entity_accuracy_certified=False,
                definitions=dict(denominator='Distinct works in current confirmed product mappings; retired sources excluded.',
                                 source_backed='Nonempty selected field with current original-source evidence; not independent human verification.',
                                 inferred='Only explicitly marked inference supports the selected field; counted separately.',
                                 missing='No current nonempty value; a year-only release keeps full release_date missing.',
                                 zero_denominator='Rate is null when no eligible entities exist.'))
