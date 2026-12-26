"""Compare historical ASIN records with later parent-level work candidates."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import html
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV.json.gz')
DEFAULT_CANDIDATES = ROOT / 'reports/ucsd2023_20261214/imdb_work_candidates.jsonl'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def title_key(value):
    value = html.unescape(re.sub(r'<[^>]*>', ' ', str(value or '')))
    return ' '.join(value.split()).casefold()


def audit(source, candidates_path, output):
    expected_path = candidates_path.with_name('imdb_work_candidates_summary.json')
    expected = json.loads(expected_path.read_text(encoding='utf-8'))
    candidate_hash = digest(candidates_path)
    if candidate_hash != expected['output_sha256']:
        raise ValueError('Candidate input hash mismatch')
    source_hash = digest(source)
    manifest = json.loads(Path(str(source) + '.manifest.json').read_text(encoding='utf-8-sig'))
    if source_hash != manifest['sha256'] or source.stat().st_size != manifest['bytes']:
        raise ValueError('Historical metadata does not match download manifest')
    candidates = {}
    with candidates_path.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['product_id'] in candidates:
                raise ValueError('Duplicate product candidate')
            candidates[row['product_id']] = row
    if len(candidates) != expected['candidates']:
        raise ValueError('Candidate count mismatch')
    historical = defaultdict(list)
    offset = 0
    with gzip.open(source, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            start = offset
            offset += len(raw)
            row = json.loads(raw)
            product = row.get('asin')
            if product in candidates:
                historical[product].append({'record_number': number, 'uncompressed_byte_start': start,
                    'uncompressed_byte_end': offset, 'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
                    'title': row.get('title'), 'category': row.get('category'), 'brand': row.get('brand')})
    output.mkdir(parents=True, exist_ok=True)
    dest = output / 'edition_review.jsonl'
    if dest.exists() or (output / 'summary.json').exists():
        raise FileExistsError('Audit output already exists')
    counts = Counter()
    with dest.open('x', encoding='utf-8', newline='\n') as stream:
        for product, row in candidates.items():
            records = historical.get(product, [])
            later = title_key(row['product_title'])
            exact = [r for r in records if later and title_key(r['title']) == later]
            status = ('historical_asin_and_full_title_agree' if len(records) == 1 and len(exact) == 1 else
                      'historical_asin_title_differs' if len(records) == 1 else
                      'historical_asin_ambiguous' if records else 'no_historical_metadata_record')
            if row['existing_mapping_comparison'] == 'conflicts_with_existing_mapping':
                disposition = 'conflict_requires_review'
            else:
                disposition = 'candidate_pending_edition_confirmation'
            counts[status] += 1
            counts[disposition] += 1
            result = {'product_id': product, 'imdb_id': row['imdb_id'],
                'later_title': row['product_title'], 'later_source_sha256': row['metadata_source_sha256'],
                'later_record_number': row['metadata_record_number'],
                'later_raw_record_sha256': row['metadata_raw_record_sha256'],
                'historical_source_sha256': source_hash, 'historical_records': records,
                'comparison': status, 'existing_mapping_comparison': row['existing_mapping_comparison'],
                'disposition': disposition, 'human_reviewed': False,
                'scope': 'Cross-snapshot ASIN and full-title comparison only; no edition identity is inferred.'}
            stream.write(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n')
    summary = {'created_at': datetime.now(timezone.utc).isoformat(), 'historical_source': str(source),
        'historical_source_sha256': source_hash, 'candidate_input_sha256': candidate_hash,
        'output_sha256': digest(dest), 'candidates': len(candidates), 'counts': dict(counts),
        'gzip_crc_verified': True, 'scope': 'Exact title comparison does not establish edition identity.'}
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=DEFAULT_SOURCE)
    p.add_argument('--candidates', type=Path, default=DEFAULT_CANDIDATES)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.source, a.candidates, a.output), ensure_ascii=False))


if __name__ == '__main__':
    main()
