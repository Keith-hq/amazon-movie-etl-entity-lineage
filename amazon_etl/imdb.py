"""IMDb public title data: stream validated evidence into REVIEW candidates only.

Official schema: https://data.imdb.com/non-commercial-datasets/
title.basics supplies work identifiers/year/genres, not full release dates,
directors or complete cast. A product title alone cannot establish work identity.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from .entities import canonical, connection, key_text, stable, now

DATA_URL = 'https://datasets.imdbws.com/title.basics.tsv.gz'
HEADER = ['tconst', 'titleType', 'primaryTitle', 'originalTitle', 'isAdult',
          'startYear', 'endYear', 'runtimeMinutes', 'genres']
SCHEMA = '''
CREATE TABLE IF NOT EXISTS imdb_candidate (
 candidate_id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES product(product_id),
 metadata_source_id TEXT NOT NULL, metadata_record_sha256 TEXT NOT NULL,
 imdb_id TEXT NOT NULL, title TEXT NOT NULL, original_title TEXT,
 release_year INTEGER, genres_json TEXT NOT NULL, title_type TEXT NOT NULL,
 match_status TEXT NOT NULL CHECK(match_status='review'), rule_version TEXT NOT NULL,
 source_url TEXT NOT NULL, source_file_sha256 TEXT NOT NULL,
 source_record_number INTEGER NOT NULL, source_record_sha256 TEXT NOT NULL,
 raw_tsv TEXT NOT NULL, evidence_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_imdb_candidate_product ON imdb_candidate(product_id);
CREATE INDEX IF NOT EXISTS ix_imdb_candidate_work ON imdb_candidate(imdb_id);
CREATE TABLE IF NOT EXISTS imdb_import_issue (
 issue_id TEXT PRIMARY KEY, source_file_sha256 TEXT NOT NULL,
 source_record_number INTEGER NOT NULL, source_record_sha256 TEXT NOT NULL,
 reason TEXT NOT NULL, raw_tsv TEXT NOT NULL
);
'''


def candidate_title_key(value: str) -> str:
    """Remove only an explicit small list of carrier/edition suffixes.

    No substring/fuzzy matching, year extraction, original-title inference or
    classification is performed. Even a single candidate remains review.
    """
    value = re.sub(r'\s*[\[(](?:DVD|Blu[ -]?ray|VHS|Widescreen(?: Edition)?|Full ?screen(?: Edition)?|Special Edition|Collector\x27s Edition|Unrated(?: Edition)?|Region [0-9])[\])]\s*$', '', value, flags=re.I)
    return key_text(value)


def verify_basics(path: str | Path, manifest_path: str | Path | None = None,
                  expected_bytes: int | None = None, head: dict | None = None) -> dict:
    """Read the complete gzip stream: this validates all member CRC/trailers."""
    path = Path(path)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if expected_bytes is not None and path.stat().st_size != expected_bytes:
        raise ValueError('Downloaded IMDb file size differs from recorded Content-Length')
    records = malformed = movies = 0
    with gzip.open(path, 'rb') as stream:
        header = stream.readline().decode('utf-8').rstrip('\r\n').split('\t')
        if header != HEADER:
            raise ValueError('Unexpected IMDb title.basics header')
        for raw in stream:
            columns = raw.decode('utf-8').rstrip('\r\n').split('\t')
            records += 1
            malformed += len(columns) != len(HEADER)
            movies += len(columns) == len(HEADER) and columns[1] == 'movie'
    result = {'path': str(path.resolve()), 'url': DATA_URL, 'bytes': path.stat().st_size,
              'sha256': digest, 'gzip_crc_valid': True, 'utf8_valid': True,
              'header_valid': True, 'records': records, 'movie_records': movies,
              'malformed_column_rows': malformed, 'verified_at': now(),
              'head': head or {}, 'license_scope': 'IMDb personal/non-commercial terms; raw data excluded from source repository'}
    if manifest_path:
        Path(manifest_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def build_candidates(db_path: str | Path, basics_path: str | Path,
                     metadata_path: str | Path, output_path: str | Path | None = None,
                     max_year: int = 2012, rule_version: str = '1.0.0') -> dict:
    """No product↔movie link is written. All evidence is explicitly review-only.

    The product inventory must exist. Uncertain/non-movie classifications remain
    unchanged. Movie-only and historical-year filtering limit candidate scope;
    these filters cannot establish an identity match.
    """
    metadata_path, basics_path = Path(metadata_path), Path(basics_path)
    title_map = {}
    metadata_records = 0
    with metadata_path.open(encoding='utf-8-sig') as stream:
        for line, text in enumerate(stream, 1):
            if not text.strip():
                continue
            row = json.loads(text)
            if row.get('source_kind') == 'synthetic_fixture' or row.get('synthetic'):
                raise ValueError('Synthetic metadata cannot enter real IMDb candidate generation')
            if not row.get('product_id') or not row.get('source_id'):
                raise ValueError(f'Metadata row {line}: missing product_id/source_id')
            title = row.get('title') or ''
            key = candidate_title_key(title)
            if not key:
                continue
            item = {'product_id': row['product_id'], 'source_id': row['source_id'],
                    'title': title, 'classification': row.get('classification'),
                    'metadata_record_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
                    'metadata_record_number': line, 'year': row.get('release_year'),
                    'directors': row.get('directors', [])}
            if item['classification'] == 'movie':
                title_map.setdefault(key, []).append(item)
            metadata_records += 1
    with basics_path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    counts = {'metadata_records': metadata_records, 'metadata_title_keys': len(title_map),
              'imdb_records_read': 0, 'movie_records_in_year_scope': 0,
              'candidate_records': 0, 'inserted_candidates': 0, 'malformed_rows': 0}
    matched_products = set()
    with connection(db_path) as db:
        db.executescript(SCHEMA)
        db.execute('PRAGMA foreign_keys=ON')
        with gzip.open(basics_path, 'rb') as stream:
            if stream.readline().decode('utf-8').rstrip('\r\n').split('\t') != HEADER:
                raise ValueError('Unexpected IMDb title.basics header')
            for record_number, raw in enumerate(stream, 2):
                counts['imdb_records_read'] += 1
                row_hash = hashlib.sha256(raw).hexdigest()
                text = raw.decode('utf-8').rstrip('\r\n')
                cols = text.split('\t')
                if len(cols) != len(HEADER):
                    db.execute('INSERT OR IGNORE INTO imdb_import_issue VALUES (?,?,?,?,?,?)',
                               (stable(digest, record_number), digest, record_number, row_hash,
                                'column_count', text))
                    counts['malformed_rows'] += 1
                    continue
                tconst, kind, title, original, adult, year, end, runtime, genres = cols
                if kind != 'movie':
                    continue
                if not re.fullmatch(r'tt\d+', tconst) or (year != '\\N' and not re.fullmatch(r'\d{4}', year)):
                    db.execute('INSERT OR IGNORE INTO imdb_import_issue VALUES (?,?,?,?,?,?)',
                               (stable(digest, record_number), digest, record_number, row_hash,
                                'invalid_identifier_or_year', text))
                    counts['malformed_rows'] += 1
                    continue
                release_year = None if year == '\\N' else int(year)
                if release_year and release_year > max_year:
                    continue
                counts['movie_records_in_year_scope'] += 1
                products = {}
                for key in {candidate_title_key(title), candidate_title_key(original)}:
                    for item in title_map.get(key, []):
                        products[(item['product_id'], item['source_id'])] = item
                for item in products.values():
                    evidence = {'title_match': 'exact_after_documented_edition_suffix_normalization',
                                'raw_product_title': item['title'], 'product_classification': item['classification'],
                                'metadata_record_number': item['metadata_record_number'],
                                'product_original_release_year': item['year'],
                                'product_directors': item['directors'], 'imdb_title_type': kind,
                                'imdb_release_year': release_year, 'max_year_filter': max_year,
                                'missing_identity_evidence': ['trusted_product_work_identifier',
                                    'independent_product_original_year_and_director_confirmation'],
                                'reason': 'A title candidate is not a confirmed product↔work identity; requires human verification against original evidence.'}
                    cid = stable(item['product_id'], item['source_id'], tconst, digest, rule_version)
                    counts['inserted_candidates'] += db.execute('INSERT OR IGNORE INTO imdb_candidate VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (cid, item['product_id'], item['source_id'], item['metadata_record_sha256'],
                         tconst, title, None if original == '\\N' else original, release_year,
                         canonical([] if genres == '\\N' else genres.split(',')), kind, 'review',
                         rule_version, DATA_URL, digest, record_number, row_hash, text, canonical(evidence), now())).rowcount
                    counts['candidate_records'] += 1
                    matched_products.add(item['product_id'])
        # gzip EOF/CRC is reached before commit; invalid gzip rolls back candidate inserts.
        counts['products_with_review_candidates'] = len(matched_products)
        counts['auto_linked_products'] = 0
        counts['gzip_crc_valid'] = True
        counts['imdb_sha256'] = digest
        counts['source_url'] = DATA_URL
        counts['scope'] = 'Review candidates only. Product classification and canonical movie/person tables are not changed.'
    if output_path:
        Path(output_path).write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding='utf-8')
    return counts
