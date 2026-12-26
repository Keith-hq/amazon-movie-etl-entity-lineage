"""Audit embedded UCSD product HTML with Scrapling without changing the warehouse."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from scrapling.parser import Selector


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV.json.gz')
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
SOURCE_URL = 'https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/metaFiles2/meta_Movies_and_TV.json.gz'
DEFAULT_OUTPUT = ROOT / 'reports/scrapling_20261214'
TITLE_PATH = re.compile(r'^/title/(tt\d{5,12})(?:/|$)')
ASIN_ROW = re.compile(r'^\s*ASIN\s*:\s*([A-Z0-9]{10})(?:\s|$)', re.IGNORECASE)


def sha256_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inspect_description(description: str, product_id: str) -> tuple[list[dict], int]:
    """Extract only links within a detail block and record its own ASIN label."""
    selector = Selector(description)
    results = []
    blocks = selector.css('#detail-bullets')
    for block in blocks:
        asins = set()
        for item in block.css('li'):
            text = ' '.join(' '.join(item.xpath('.//text()').getall()).split())
            match = ASIN_ROW.match(text)
            if match:
                asins.add(match.group(1).upper())
        for anchor in block.css('a[href]'):
            href = str(anchor.attrib.get('href', ''))
            parsed = urlsplit(href)
            host = (parsed.hostname or '').lower()
            match = TITLE_PATH.match(parsed.path)
            if parsed.scheme.lower() not in {'http', 'https'} or host not in {'imdb.com', 'www.imdb.com', 'm.imdb.com'} or not match:
                continue
            results.append({
                'imdb_id': match.group(1),
                'imdb_url': href,
                'anchor_text': ' '.join(' '.join(anchor.xpath('.//text()').getall()).split()),
                'embedded_asins': sorted(asins),
                'asin_correspondence': bool(product_id) and asins == {product_id.upper()},
            })
    return results, len(blocks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--db', type=Path, default=DATABASE)
    parser.add_argument('--output-dir', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    source_hash = sha256_file(args.source)
    previous = json.loads((ROOT / 'reports/real_evidence/explicit_product_work_links.json').read_text(encoding='utf-8'))
    old_accepted = {(row['product_id'], row['imdb_id']) for row in previous['validated_movies']}
    old_excluded = {(row['product_id'], row['imdb_id']) for row in previous['excluded']}
    old_pairs = old_accepted | old_excluded
    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True) as db:
        inventory = {row[0] for row in db.execute('SELECT product_id FROM product')}

    counts = Counter()
    output_rows = []
    offset = 0
    with gzip.open(args.source, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            start = offset
            offset += len(raw)
            record = json.loads(raw)
            counts['metadata_records'] += 1
            product_id = str(record.get('asin') or '')
            descriptions = record.get('description') or []
            if not isinstance(descriptions, list):
                descriptions = [descriptions]
            for index, description in enumerate(descriptions):
                if not isinstance(description, str):
                    counts['non_string_descriptions'] += 1
                    continue
                counts['description_strings'] += 1
                if '<' not in description:
                    continue
                counts['html_descriptions_parsed'] += 1
                links, blocks = inspect_description(description, product_id)
                counts['detail_blocks'] += blocks
                for link in links:
                    pair = (product_id, link['imdb_id'])
                    output_rows.append({
                        'product_id': product_id,
                        'product_title': record.get('title'),
                        **link,
                        'inventory_member': product_id in inventory,
                        'previous_evidence': 'validated_movie' if pair in old_accepted else 'excluded' if pair in old_excluded else 'not_in_explicit_link_evidence',
                        'source_url': SOURCE_URL,
                        'source_file': str(args.source.resolve()),
                        'source_file_sha256': source_hash,
                        'record_number': number,
                        'uncompressed_byte_start': start,
                        'uncompressed_byte_end': offset,
                        'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
                        'description_index': index,
                        'description_utf8_sha256': hashlib.sha256(description.encode('utf-8')).hexdigest(),
                        'extraction': 'scrapling_selector_detail_bullets',
                        'human_annotation': False,
                    })
    candidate_pairs = {(row['product_id'], row['imdb_id']) for row in output_rows if row['asin_correspondence']}
    inventory_pairs = {(row['product_id'], row['imdb_id']) for row in output_rows if row['asin_correspondence'] and row['inventory_member']}
    summary = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'scrapling_version': importlib.metadata.version('scrapling'),
        'source_file': str(args.source.resolve()),
        'source_url': SOURCE_URL,
        'source_bytes': args.source.stat().st_size,
        'source_sha256': source_hash,
        'gzip_complete': True,
        'counts': dict(counts),
        'inventory_product_count': len(inventory),
        'extracted_link_rows': len(output_rows),
        'asin_matched_link_rows': sum(row['asin_correspondence'] for row in output_rows),
        'asin_mismatched_link_rows': sum(not row['asin_correspondence'] for row in output_rows),
        'asin_matched_distinct_pairs': len(candidate_pairs),
        'asin_matched_inventory_distinct_pairs': len(inventory_pairs),
        'previous_explicit_pairs': len(old_pairs),
        'previous_validated_movie_pairs': len(old_accepted),
        'previous_excluded_pairs': len(old_excluded),
        'new_matched_pairs_not_in_previous_explicit_evidence': [list(pair) for pair in sorted(candidate_pairs - old_pairs)],
        'new_inventory_pairs_not_in_previous_explicit_evidence': [list(pair) for pair in sorted(inventory_pairs - old_pairs)],
        'previous_pairs_not_in_matched_output': [list(pair) for pair in sorted(old_pairs - candidate_pairs)],
        'scope': 'Full UCSD source scan. Scrapling parsed HTML descriptions offline. Candidate links require matching ASIN within the same detail-bullets block; movie identity is not automatically accepted.',
    }
    with (args.output_dir / 'ucsd_embedded_links.jsonl').open('w', encoding='utf-8', newline='\n') as output:
        for row in output_rows:
            output.write(json.dumps(row, ensure_ascii=False) + '\n')
    (args.output_dir / 'ucsd_embedded_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
