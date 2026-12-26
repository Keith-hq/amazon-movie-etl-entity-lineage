"""Match the 2023 UCSD metadata against the existing product inventory."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV_2023.jsonl.gz')
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
OUTPUT = ROOT / 'reports/ucsd2023_20261214'
URL = 'https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/meta_categories/meta_Movies_and_TV.jsonl.gz'


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(str(SOURCE) + '.manifest.json')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    source_hash = file_sha256(SOURCE)
    if SOURCE.stat().st_size != manifest['bytes'] or source_hash != manifest['sha256']:
        raise ValueError('Metadata file differs from its verified download manifest')

    with sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True) as db:
        products = {row[0] for row in db.execute('SELECT product_id FROM product')}
        already_mapped = {row[0] for row in db.execute('SELECT DISTINCT product_id FROM current_product_movie')}

    counts = Counter()
    field_counts = Counter()
    unique_products: set[str] = set()
    duplicates: set[str] = set()
    mapped: set[str] = set()
    output_path = OUTPUT / 'inventory_matches.jsonl'
    source_offset = 0
    with gzip.open(SOURCE, 'rb') as stream, output_path.open('w', encoding='utf-8', newline='\n') as output:
        for line_number, raw in enumerate(stream, 1):
            start_offset = source_offset
            source_offset += len(raw)
            row = json.loads(raw)
            counts['source_records'] += 1
            parent_asin = row.get('parent_asin')
            if not isinstance(parent_asin, str) or parent_asin not in products:
                continue
            counts['matching_rows'] += 1
            if parent_asin in unique_products:
                duplicates.add(parent_asin)
            unique_products.add(parent_asin)
            if parent_asin in already_mapped:
                mapped.add(parent_asin)
            for key, value in row.items():
                if value not in (None, '', [], {}):
                    field_counts[key] += 1
            record = {
                'product_id': parent_asin,
                'matching_basis': 'exact_string_parent_asin_candidate',
                'already_mapped_to_work': parent_asin in already_mapped,
                'source_url': URL,
                'source_file': str(SOURCE),
                'source_file_sha256': source_hash,
                'record_number': line_number,
                'uncompressed_byte_start': start_offset,
                'uncompressed_byte_end': source_offset,
                'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
                'metadata': row,
            }
            output.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')

    summary = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source_url': URL,
        'source_path': str(SOURCE),
        'source_bytes': SOURCE.stat().st_size,
        'source_sha256': source_hash,
        'download_manifest': str(manifest_path),
        'gzip_crc_verified': True,
        'inventory_products': len(products),
        'metadata_rows': counts['source_records'],
        'matching_rows': counts['matching_rows'],
        'matched_distinct_products': len(unique_products),
        'matched_previously_mapped_products': len(mapped),
        'matched_without_existing_work_mapping': len(unique_products - already_mapped),
        'duplicate_parent_asins': len(duplicates),
        'nonempty_fields_in_matching_rows': dict(field_counts),
        'match_output': str(output_path),
        'match_output_sha256': file_sha256(output_path),
        'scope': 'Exact parent_asin equality only. A matched identifier is a candidate and does not alone establish movie identity, version-level attributes, or live page access.',
    }
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
