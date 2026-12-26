"""Audit review ASIN-to-parent links for products missing historical metadata."""
from collections import Counter
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
REVIEWS = RAW / 'reviews_Movies_and_TV_2023.jsonl.gz'
META = RAW / 'meta_Movies_and_TV_2023.jsonl.gz'
DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
INVENTORY = ROOT / 'reports/acquisition_20261214/all_products.csv'
OUT = ROOT / 'reports/review_parent_audit_20261214'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_manifest(path):
    manifest = json.loads(Path(str(path) + '.manifest.json').read_text(encoding='utf-8-sig'))
    if path.stat().st_size != manifest['bytes'] or sha(path) != manifest['sha256']:
        raise ValueError(f'Source differs from manifest: {path}')
    return manifest


def main():
    review_manifest, meta_manifest = checked_manifest(REVIEWS), checked_manifest(META)
    if not review_manifest['gzip_crc_verified']:
        raise ValueError('Reviews have not passed gzip CRC')
    with INVENTORY.open(encoding='utf-8-sig', newline='') as stream:
        pending = {row['product_id'] for row in csv.DictReader(stream) if row['crawl_status'] == 'not_collected'}
    with sqlite3.connect(DB.resolve().as_uri() + '?mode=ro', uri=True) as db:
        covered = {row[0] for row in db.execute('SELECT product_id FROM sup_historical_record UNION SELECT product_id FROM sup_inventory_candidate UNION SELECT product_id FROM sup_snap_2006_product WHERE title IS NOT NULL')}
    target = pending - covered
    if OUT.exists():
        raise FileExistsError(OUT)
    OUT.mkdir(parents=True)
    links = {}
    counts = Counter()
    offset = 0
    with gzip.open(REVIEWS, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            start = offset
            offset += len(raw)
            row = json.loads(raw)
            product, parent = row.get('asin'), row.get('parent_asin')
            if product in target and isinstance(parent, str) and parent:
                key = (product, parent)
                if key not in links:
                    links[key] = {'product_id': product, 'parent_asin': parent, 'review_count': 0,
                                  'review_line': number, 'review_start': start, 'review_end': offset,
                                  'review_raw_sha256': hashlib.sha256(raw).hexdigest()}
                links[key]['review_count'] += 1
            counts['review_lines'] += 1
            if number % 5000000 == 0:
                print(f'review rows {number}, links {len(links)}', flush=True)
    parents = {key[1] for key in links}
    metadata = {}
    offset = 0
    with gzip.open(META, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            start = offset
            offset += len(raw)
            row = json.loads(raw)
            parent = row.get('parent_asin')
            if parent in parents:
                metadata.setdefault(parent, []).append({'line': number, 'start': start, 'end': offset,
                    'raw_sha256': hashlib.sha256(raw).hexdigest(), 'record': row})
            counts['metadata_lines'] += 1
    output = OUT / 'parent_links.jsonl'
    with output.open('x', encoding='utf-8', newline='\n') as stream:
        for key in sorted(links):
            item = links[key]
            item['metadata_records'] = metadata.get(key[1], [])
            stream.write(json.dumps(item, ensure_ascii=False, separators=(',', ':')) + '\n')
    linked = {product for product, _ in links}
    with_metadata = {product for product, parent in links if metadata.get(parent)}
    with_title = {product for product, parent in links if any(m['record'].get('title') for m in metadata.get(parent, []))}
    per_product = Counter(product for product, _ in links)
    summary = {'generated_at': datetime.now(timezone.utc).isoformat(), 'inventory_sha256': sha(INVENTORY),
        'review_url': review_manifest['url'], 'review_sha256': review_manifest['sha256'],
        'metadata_url': meta_manifest['url'], 'metadata_sha256': meta_manifest['sha256'],
        'target_products': len(target), 'products_with_review_link': len(linked),
        'products_with_parent_metadata': len(with_metadata), 'products_with_parent_title': len(with_title),
        'products_with_multiple_parents': sum(n > 1 for n in per_product.values()),
        'products_without_parent_metadata': len(target - with_metadata), 'distinct_product_parent_pairs': len(links),
        'counts': dict(counts), 'output_sha256': sha(output),
        'scope': 'Review ASIN equality and source parent relation only. Parent attributes are not confirmed child attributes or work identities.'}
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
