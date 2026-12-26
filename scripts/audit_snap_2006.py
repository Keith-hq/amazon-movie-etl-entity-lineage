"""Match SNAP product records to the previously uncovered review inventory."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/amazon-meta-2006.txt.gz')
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def records(stream):
    block, start, offset = [], None, 0
    for raw in stream:
        if raw.startswith(b'Id:'):
            if block:
                yield start, offset, b''.join(block)
            block, start = [raw], offset
        elif block:
            block.append(raw)
        offset += len(raw)
    if block:
        yield start, offset, b''.join(block)


def fields(raw):
    result = {}
    for line in raw.splitlines():
        value = line.strip()
        for field in (b'Id:', b'ASIN:', b'title:', b'group:'):
            if value.startswith(field):
                key = field[:-1].decode('ascii').lower()
                if key in result:
                    raise ValueError(f'Duplicate {key} field')
                result[key] = value[len(field):].strip().decode('utf-8', errors='replace')
        if value == b'discontinued product':
            result['discontinued'] = True
        if value.startswith(b'reviews:'):
            break
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--db', type=Path, default=DATABASE)
    parser.add_argument('--inventory', type=Path, default=ROOT / 'reports/acquisition_20261214/all_products.csv')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(Path(str(args.source) + '.manifest.json').read_text(encoding='utf-8-sig'))
    source_hash = sha(args.source)
    if source_hash != manifest['sha256'] or args.source.stat().st_size != manifest['bytes'] or not manifest['gzip_crc_verified']:
        raise ValueError('Downloaded source does not match its validated manifest')
    with args.inventory.open(encoding='utf-8-sig', newline='') as stream:
        pending = {row['product_id'] for row in csv.DictReader(stream) if row['crawl_status'] == 'not_collected'}
    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True) as db:
        covered = {r[0] for r in db.execute('SELECT product_id FROM sup_historical_record UNION SELECT product_id FROM sup_inventory_candidate')}
    target = pending - covered
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output / 'new_source_matches.jsonl'
    summary_path = args.output / 'summary.json'
    if output.exists() or summary_path.exists():
        raise FileExistsError('Output already exists')
    counts = Counter()
    matched = set()
    titled_products = set()
    with gzip.open(args.source, 'rb') as source, output.open('x', encoding='utf-8', newline='\n') as out:
        for start, end, raw in records(source):
            item = fields(raw)
            counts['source_records'] += 1
            product = item.get('asin')
            if product not in target:
                continue
            counts['matched_records'] += 1
            counts['with_title' if item.get('title') else 'without_title'] += 1
            counts['discontinued' if item.get('discontinued') else 'not_marked_discontinued'] += 1
            counts['group_' + (item.get('group') or 'unknown')] += 1
            matched.add(product)
            if item.get('title'):
                titled_products.add(product)
            result = {'product_id': product, 'title': item.get('title'), 'group': item.get('group'),
                      'discontinued': bool(item.get('discontinued')), 'source_record_id': item.get('id'),
                      'source_url': manifest['url'], 'source_sha256': source_hash, 'uncompressed_start': start,
                      'uncompressed_end': end, 'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
                      'match_basis': 'exact_asin', 'scope': 'Historical product record, not a live page or confirmed film identity.'}
            out.write(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n')
    summary = {'generated_at': datetime.now(timezone.utc).isoformat(), 'source_url': manifest['url'],
               'source_sha256': source_hash, 'source_bytes': manifest['bytes'], 'gzip_crc_verified': True,
               'inventory_sha256': sha(args.inventory), 'pending_products': len(pending),
               'previously_uncovered_products': len(target), 'newly_matched_products': len(matched),
               'matched_products_with_title': len(titled_products),
               'still_unmatched_products': len(target - matched), 'counts': dict(counts),
               'output_sha256': sha(output), 'scope': 'Source ASIN equality only; evidence does not imply a confirmed work match.'}
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
