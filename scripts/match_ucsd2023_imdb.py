"""Create review-only work candidates from UCSD 2023 and official IMDb files."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amazon_etl.entities import key_text
from amazon_etl.imdb import candidate_title_key
from scripts.build_catalog_evidence import HEADERS, choose_identity, excluded_product, usable_name
from scripts.build_real_evidence import file_sha, read_tsv, record_provenance

RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
OUT = ROOT / 'reports/ucsd2023_20261214'
INPUT = OUT / 'inventory_matches.jsonl'


def names(value):
    values = value if isinstance(value, list) else [value]
    return [part.strip() for item in values if isinstance(item, str) for part in item.split(',') if usable_name(part.strip())]


def main():
    with sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True) as db:
        years = {asin: datetime.fromtimestamp(ts, timezone.utc).year for asin, ts in db.execute(
            'SELECT product_id, MIN(review_time) FROM review NOT INDEXED GROUP BY product_id') if ts is not None}
        existing = defaultdict(set)
        for product_id, imdb_id in db.execute('SELECT p.product_id,m.imdb_id FROM current_product_movie p JOIN movie m ON p.movie_id=m.movie_id'):
            existing[product_id].add(imdb_id)
    print(json.dumps({'stage': 'inventory', 'products': len(years)}), flush=True)

    products, keys, target_names = [], set(), set()
    counts = Counter()
    with INPUT.open(encoding='utf-8') as stream:
        for line in stream:
            source = json.loads(line)
            row = source['metadata']
            asin = source['product_id']
            title = html.unescape(str(row.get('title') or '')).strip()
            categories = row.get('categories') or []
            if not isinstance(categories, list):
                categories = [categories]
            if not title or excluded_product(title, categories) or asin not in years:
                counts['missing_title_year_or_excluded_product'] += 1
                continue
            details = row.get('details') or {}
            if not isinstance(details, dict):
                details = {}
            actor_names = names(details.get('Actors')) + names(details.get('Starring'))
            director_names = names(details.get('Director')) + names(details.get('Directors'))
            if not actor_names and not director_names:
                counts['missing_people'] += 1
                continue
            fields = {'Actors': ','.join(actor_names), 'Directors': ','.join(director_names)}
            product = {'product_id': asin, 'product_title': title, 'brand': '', 'fields': fields,
                       'first_review_year': years[asin], 'metadata_record_number': source['record_number'],
                       'metadata_raw_record_sha256': source['raw_record_sha256'],
                       'metadata_source_sha256': source['source_file_sha256'],
                       'metadata_uncompressed_byte_start': source['uncompressed_byte_start'],
                       'metadata_uncompressed_byte_end': source['uncompressed_byte_end']}
            products.append(product)
            keys.add(candidate_title_key(title))
            target_names.update(key_text(n) for n in actor_names + director_names)
    print(json.dumps({'stage': 'metadata', 'eligible_records': len(products), 'title_keys': len(keys), 'names': len(target_names)}), flush=True)

    manifests = {}
    def scan(name):
        path = RAW / name
        digest = file_sha(path)
        count = 0
        for number, raw, row in read_tsv(path, HEADERS[name]):
            count += 1
            yield number, raw, row, digest
        manifests[name] = {'sha256': digest, 'bytes': path.stat().st_size, 'records': count, 'gzip_crc_valid': True}
        print(json.dumps({'stage': name, 'records': count}), flush=True)

    by_title, works = defaultdict(set), {}
    for number, raw, row, digest in scan('title.basics.tsv.gz'):
        matched = {key_text(row['primaryTitle']), key_text(row['originalTitle'])} & keys
        if matched:
            works[row['tconst']] = record_provenance(RAW / 'title.basics.tsv.gz', number, raw, row, digest)
            for key in matched:
                by_title[key].add(row['tconst'])
    crew, director_ids = {}, set()
    for number, raw, row, digest in scan('title.crew.tsv.gz'):
        if row['tconst'] in works:
            crew[row['tconst']] = record_provenance(RAW / 'title.crew.tsv.gz', number, raw, row, digest)
            director_ids.update(row['directors'].split(','))
    people = {}
    for number, raw, row, digest in scan('name.basics.tsv.gz'):
        if row['nconst'] in director_ids or key_text(row['primaryName']) in target_names:
            people[row['nconst']] = record_provenance(RAW / 'name.basics.tsv.gz', number, raw, row, digest)
    principals = defaultdict(list)
    for number, raw, row, digest in scan('title.principals.tsv.gz'):
        if row['tconst'] in works and row['nconst'] in people and row['category'] in ('actor', 'actress'):
            principals[row['tconst']].append(record_provenance(RAW / 'title.principals.tsv.gz', number, raw, row, digest))

    statuses = Counter()
    output = OUT / 'imdb_work_candidates.jsonl'
    with output.open('w', encoding='utf-8', newline='\n') as stream:
        for item in products:
            ids = sorted(by_title[candidate_title_key(item['product_title'])])
            result, reason = choose_identity(item, [works[t] for t in ids], people, principals, crew)
            if reason:
                counts[reason] += 1
                continue
            work_id = result['work']['tconst']
            old_ids = existing[item['product_id']]
            status = ('no_existing_work_mapping' if not old_ids else
                      'consistent_with_existing_mapping' if old_ids == {work_id} else 'conflicts_with_existing_mapping')
            statuses[status] += 1
            item.update({'imdb_id': work_id, 'imdb_work_evidence': result['work'], 'same_work_credit_evidence': result['support'],
                         'all_exact_title_candidate_ids': ids, 'existing_mapping_imdb_ids': sorted(old_ids, key=str),
                         'existing_mapping_comparison': status, 'parent_asin_identity': 'exact_string_match_not_independently_confirmed',
                         'identity_status': 'candidate_pending_review', 'human_annotation': False})
            stream.write(json.dumps(item, ensure_ascii=False, separators=(',', ':')) + '\n')
    summary = {'source': str(INPUT), 'source_sha256': file_sha(INPUT), 'policy': 'Existing catalog exact-title and same-work credits rule; 2023 details Actors/Starring and Director/Directors are the only credit inputs. Existing movie mapping is never changed. Exact parent_asin equality requires independent product identity review.',
               'eligible_products': len(products), 'counts': dict(counts), 'candidate_statuses': dict(statuses),
               'candidates': sum(statuses.values()), 'imdb_source_manifests': manifests, 'output': str(output), 'output_sha256': file_sha(output)}
    (OUT / 'imdb_work_candidates_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
