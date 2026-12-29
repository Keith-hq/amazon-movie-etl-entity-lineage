"""Verify the three stored first-film Amazon snapshots against IMDb and SNAP."""
from __future__ import annotations

import argparse
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))

from dw_project.scripts.build_relational_v2 import SOURCE as ODS
from dw_project.scripts.reconcile_catalog import readonly
from dw_project.scripts.reconcile_review_editions import fingerprints

FILM = 'tt0241527'
ANCHOR = '5550130718'
CANDIDATES = ('0790767325', '079076735X', ANCHOR)
TITLE = "Harry Potter and the Sorcerer's Stone"


def imdb_rows(path, identifier):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    prefix = identifier.encode() + b'\t'
    with gzip.open(path, 'rb') as stream:
        header = stream.readline().decode('utf-8').rstrip().split('\t')
        for number, raw in enumerate(stream, 2):
            if raw.startswith(prefix):
                yield dict(zip(header, raw.decode('utf-8').rstrip('\r\n').split('\t'))), {
                    'url': f'https://datasets.imdbws.com/{path.name}', 'file_sha256': digest,
                    'line_number': number, 'raw_sha256': hashlib.sha256(raw).hexdigest(),
                }


def verify(ods_path, catalog, output, imdb_dir):
    if output.exists():
        raise FileExistsError(output)
    work, title_source = next(imdb_rows(imdb_dir / 'title.basics.tsv.gz', FILM))
    crew, crew_source = next(imdb_rows(imdb_dir / 'title.crew.tsv.gz', FILM))
    if work['titleType'] != 'movie' or work['primaryTitle'] != TITLE or work['startYear'] != '2001':
        raise ValueError('Unexpected IMDb first-film record')
    if 'nm0001060' not in crew['directors'].split(','):
        raise ValueError('Chris Columbus IMDb director link could not be verified')
    director, director_source = next(imdb_rows(imdb_dir / 'name.basics.tsv.gz', 'nm0001060'))
    if director['primaryName'] != 'Chris Columbus':
        raise ValueError('IMDb director name did not match')
    with closing(readonly(ods_path)) as ods, closing(readonly(catalog)) as source:
        rows = dict()
        for asin in CANDIDATES:
            page = ods.execute("""
                SELECT title,final_url,content_sha256,fetched_at,parsed_json
                FROM sup_page_product WHERE product_id=?
            """, (asin,)).fetchone()
            if page is None or not page[0].casefold().startswith(TITLE.casefold()) or '/dp/' + asin not in page[1]:
                raise ValueError(f'Original first-film product page missing or mismatched: {asin}')
            rows[asin] = page
        details = json.loads(rows[ANCHOR][4])['evidence']['details']
        if details.get('director', '').strip().casefold() != 'columbus, chris':
            raise ValueError('Anchor snapshot did not show the same film director')
        anchor_reviews = fingerprints(ods, ANCHOR)
        changes = []
        for asin, (title, url, digest, acquired, _) in rows.items():
            reviews = fingerprints(ods, asin)
            common = sorted(reviews.keys() & anchor_reviews.keys())
            if len({reviews[token][1] for token in common}) != 2:
                raise ValueError(f'Both first-film review records must corroborate the product page: {asin}')
            evidence = {
                'rule': 'first-film exact title and edition wording; anchor page with explicit IMDb-confirmed director; both original reviews match anchor',
                'title': title, 'url': url, 'snapshot_sha256': digest, 'acquired_at': acquired,
                'anchor_product_id': ANCHOR, 'anchor_director_raw': details['director'],
                'imdb_work': title_source, 'imdb_crew': crew_source, 'imdb_director': director_source,
                'review_id_pairs': [[reviews[token][0], anchor_reviews[token][0]] for token in common],
            }
            changes.append((f'imdb:{FILM}', json.dumps(evidence, ensure_ascii=False), asin))
        with closing(sqlite3.connect(output)) as target:
            source.backup(target)
            with target:
                target.execute("""
                    CREATE TABLE verified_work (
                        movie_id TEXT PRIMARY KEY,title TEXT,original_title TEXT,release_year INTEGER,
                        imdb_id TEXT,genres TEXT,director_id TEXT,director_name TEXT
                    )
                """)
                target.execute('INSERT INTO verified_work VALUES (?,?,?,?,?,?,?,?)', (
                    f'imdb:{FILM}', work['primaryTitle'], work['originalTitle'], int(work['startYear']),
                    FILM, work['genres'], 'imdb:nm0001060', director['primaryName'],
                ))
                updated = target.executemany("""
                    UPDATE decision SET classification='movie',movie_id=?,reason='page_title_director_and_shared_reviews',
                        evidence_json=?,rule_version='harry-potter-first-film-v1'
                    WHERE product_id=? AND classification='uncertain' AND reason='insufficient_verified_evidence'
                """, changes).rowcount
                if updated != len(CANDIDATES):
                    raise ValueError('First-film candidates changed since the evidence review')
    print(f'Verified {len(CANDIDATES)} distinct ASIN pages and edition links for IMDb {FILM}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ods', type=Path, default=ODS)
    parser.add_argument('--imdb-dir', type=Path, default=ODS.parent / 'raw')
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    verify(args.ods, args.catalog, args.output, args.imdb_dir)
