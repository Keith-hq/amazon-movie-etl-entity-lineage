"""Verify high-review, undecided editions against already identified film products."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
from amazon_etl.entities import key_text
from dw_project.scripts.reconcile_catalog import catalog_records, readonly, VERSION

SUFFIX = re.compile(r"\s*(?:\[([^\[\]]+)\]|\(([^()]+)\)|\s+-\s+(UK Version))\s*$", re.I)
EDITION_WORDS = re.compile(
    r'\b(?:edition|blu[ -]?ray|dvd|vhs|uhd|widescreen|full[ -]?screen|\d+d|disc|version|region)\b',
    re.I,
)
MIXED_WORKS = re.compile(r'\b(?:collection|trilogy|double feature|triple feature|box set|season|episode|series)\b', re.I)


def edition_title(title):
    title = (title or '').strip()
    while tail := SUFFIX.search(title):
        note = next(group for group in tail.groups() if group is not None)
        if not EDITION_WORDS.search(note) or MIXED_WORKS.search(note):
            break
        title = title[:tail.start()].rstrip()
    return key_text(title)


def fingerprints(connection, asin, max_rows=300):
    rows = connection.execute("""
        SELECT source_review_id,reviewer_id,review_time,score,summary,review_text
        FROM review WHERE product_id=? ORDER BY source_review_id LIMIT ?
    """, (asin, max_rows))
    evidence = {}
    for rid, user, when, score, brief, body in rows:
        if not user or len((body or '').strip()) < 60:
            continue
        values = json.dumps([user, when, score, brief, body], ensure_ascii=False)
        token = hashlib.sha256(values.encode('utf-8')).hexdigest()
        evidence[token] = (rid, user)
    return evidence


def corroborate(item, anchor):
    """Require duplicated long records from independent reviewer IDs."""
    shared = sorted(item.keys() & anchor.keys())
    users = {item[key][1] for key in shared}
    if len(users) < 3:
        return None
    return {'exact_shared_reviews': len(shared), 'distinct_reviewers': len(users),
            'review_id_pairs': [[item[key][0], anchor[key][0]] for key in shared[:8]]}


def extend(base, catalog, ods_path, output, limit=10000):
    if output.exists():
        raise FileExistsError(output)
    with closing(readonly(base)) as dw, closing(readonly(catalog)) as source, closing(readonly(ods_path)) as ods:
        dw.execute('ATTACH ? AS incoming', (catalog.resolve().as_uri() + '?mode=ro',))
        targets = set(row[0] for row in dw.execute("""
            WITH counts AS (SELECT product_id,COUNT(*) AS reviews FROM fact_review GROUP BY 1)
            SELECT d.product_id FROM incoming.decision d JOIN counts USING(product_id)
            WHERE d.classification='uncertain' AND d.reason='insufficient_verified_evidence' AND counts.reviews>=3
            ORDER BY reviews DESC,d.product_id LIMIT ?
        """, (limit,)))
        anchors = defaultdict(dict)
        candidates = defaultdict(set)
        for asin, mid, title, original in dw.execute("""
            SELECT d.product_id,m.movie_id,m.title,m.original_title
            FROM incoming.decision d JOIN dim_movie m USING(movie_id) WHERE d.classification='movie'
        """):
            for title_text in (title, original):
                if title_text:
                    anchors[key_text(title_text)].setdefault(mid, set()).add(asin)
        for asin, title, _, _, origin, locator in catalog_records(ods):
            if asin in targets:
                key = edition_title(title)
                if key in anchors and not MIXED_WORKS.search(title or ''):
                    candidates[asin].add((key, title, origin, locator))
        print(f'{len(targets):,} priority products, {len(candidates):,} exact feature-title candidates', flush=True)

        # Matching a fingerprint alone is insufficient: retailers can pool
        # reviews across products. The exact edition title is required too.
        anchor_cache = {}
        confirmed = []
        for asin, evidence in sorted(candidates.items()):
            possible = {mid for key, *_ in evidence for mid in anchors[key]}
            if len(possible) != 1:
                continue
            mid, = possible
            reviews = fingerprints(ods, asin)
            matched = None
            for key, title, origin, locator in sorted(evidence):
                for other in sorted(anchors[key][mid]):
                    if other not in anchor_cache:
                        anchor_cache[other] = fingerprints(ods, other)
                    shared = corroborate(reviews, anchor_cache[other])
                    if shared:
                        matched = {**shared, 'anchor_asin': other, 'source': origin, 'location': locator,
                                   'catalog_title': title, 'normalized_title': key, 'movie_id': mid}
                        break
                if matched:
                    break
            if matched:
                confirmed.append((mid, json.dumps(matched, ensure_ascii=False), VERSION + '+review-edition-v1', asin))
        with closing(sqlite3.connect(output)) as destination:
            source.backup(destination)
            with destination:
                destination.executemany("""
                    UPDATE decision SET classification='movie',movie_id=?,reason='verified_title_and_shared_reviews',
                        evidence_json=?,rule_version=?
                    WHERE product_id=? AND classification='uncertain' AND reason='insufficient_verified_evidence'
                """, confirmed)
        print(f'{len(confirmed):,} additional edition links verified', flush=True)


if __name__ == '__main__':
    root = PROJECT / 'dw_project/data'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=root / 'relational_v2/dw_relational.sqlite')
    parser.add_argument('--ods', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite'))
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=10000)
    args = parser.parse_args()
    extend(args.base, args.catalog, args.ods, args.output, args.limit)
