"""Reconcile the SNAP ASIN inventory with source-backed film and product evidence."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import gzip
import json
from pathlib import Path
import re
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))

from amazon_etl.entities import key_text
from amazon_etl.imdb import candidate_title_key
from amazon_etl.metadata import classify
from dw_project.scripts.build_relational_v2 import OUT as BASE, SOURCE as ODS, SUP

VERSION = 'course-catalog-v3.0.0'
TV_TYPES = {'tvSeries', 'tvMiniSeries', 'tvEpisode', 'tvSpecial', 'tvShort', 'tvPilot'}
NON_FILM = {'series', 'collection', 'concert_other', 'non_movie'}
EXCLUDED_CATEGORY = {'exercise & fitness', 'instructional', 'software', 'video games', 'blank media'}
TV_PATH = re.compile(r'\b(?:complete|entire)\s+(?:series|season)\b|\b(?:season|series|episode)\s*(?:[:#-]\s*)?(?:\d+|one|two|three|four|five)\b', re.I)


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def prior_classification(title, category):
    paths = category if isinstance(category, list) else []
    if paths and all(isinstance(item, str) for item in paths):
        paths = [paths]
    paths = [[term.strip().casefold() for term in path if isinstance(term, str)]
             for path in paths if isinstance(path, list)]
    heads = {tuple(path[:2]) for path in paths}
    typed, _ = classify({'title': title, 'category': paths})
    if typed in NON_FILM:
        return typed
    if ('movies & tv', 'tv') in heads and ('movies & tv', 'movies') not in heads:
        return 'series' if TV_PATH.search(title or '') else None
    if any(path and path[-1] in EXCLUDED_CATEGORY for path in paths):
        return 'non_movie'
    if any(path and path[-1] in {'music videos & concerts', 'music video & concerts'} for path in paths):
        return 'concert_other'
    return None


def movie_decision(classification, candidates, signals):
    """Return the final product class, selected film, and decision reason."""
    kinds = {kind for _, kind, _ in candidates}
    identities = {mid for mid, _, _ in candidates}
    if len(identities) > 1 or len(kinds) > 1:
        return 'uncertain', None, 'conflicting_work_identity'
    if candidates:
        mid, kind, _ = candidates[0]
        if kind == 'movie':
            if classification in NON_FILM or signals:
                return 'uncertain', None, 'film_identity_conflicts_with_product_type'
            return 'movie', mid, 'confirmed_feature_identity'
        if kind in TV_TYPES:
            return 'series', None, 'confirmed_imdb_tv_type'
        if kind == 'tvMovie':
            return 'non_movie', None, 'television_film_outside_feature_scope'
        if classification in NON_FILM:
            return classification, None, 'existing_non_feature_class'
        return 'uncertain', None, 'ambiguous_video_or_unsupported_work_type'
    if classification in NON_FILM:
        return classification, None, 'existing_non_feature_class'
    if len(signals) == 1 and classification != 'movie':
        return next(iter(signals)), None, 'explicit_non_feature_catalog_evidence'
    if classification == 'movie' and not signals:
        return 'movie', None, 'existing_movie_class_without_verified_work'
    return 'uncertain', None, 'conflicting_product_type' if signals else 'insufficient_verified_evidence'


def imdb_title_candidates(path, keys):
    result = defaultdict(set)
    types = {}
    with gzip.open(path, 'rt', encoding='utf-8', newline='') as stream:
        reader = csv.reader(stream, delimiter='\t', quoting=csv.QUOTE_NONE)
        header = next(reader)
        if header[:6] != ['tconst', 'titleType', 'primaryTitle', 'originalTitle', 'isAdult', 'startYear']:
            raise ValueError('Unexpected title.basics schema')
        for mid, kind, title, original, _, year, *_ in reader:
            # Unknown dates participate in ambiguity; modern titles published
            # after the last SNAP review cannot be the historical product.
            if year.isdigit() and int(year) > 2012:
                continue
            found = {key_text(title), key_text(original)} & keys
            if found:
                for key in found:
                    result[key].add(mid)
                types[mid] = kind
    return result, types


def catalog_records(ods):
    for row in ods.execute('SELECT product_id,title,brand,categories_json FROM sup_ucsd_all_product'):
        asin, title, brand, category = row
        yield asin, title, [brand], json.loads(category or '[]'), 'ucsd_all', asin
    for asin, title, cats, digest, line in ods.execute('SELECT product_id,title,categories_json,source_sha256,line_number FROM sup_snap_2014_product'):
        yield asin, title, [], json.loads(cats or '[]'), 'snap_2014', f'{digest}:{line}'
    for asin, title, raw, known in ods.execute('SELECT product_id,title,normalized_json,source_id FROM metadata_product'):
        item = json.loads(raw)
        names = [credit.get('name') for role in ('directors', 'cast') for credit in item.get(role, [])]
        cats = item.get('classification_evidence', {}).get('category', [])
        yield asin, title, names, cats, 'ucsd_2018', known
    for table, url_field in [('sup_page_product', 'final_url'), ('sup_reader_product', 'target_url')]:
        for asin, title, raw, url, digest in ods.execute(f'SELECT product_id,title,parsed_json,{url_field},content_sha256 FROM {table}'):
            item = json.loads(raw or '{}')
            details = item.get('details') or item.get('evidence', {}).get('details') or {}
            names = [credit.get('name') for role in ('directors', 'cast', 'starring') for credit in item.get(role, [])]
            for field in ('actors', 'director', 'directors', 'starring'):
                names.extend(str(details.get(field, '')).split(','))
            crumbs = str(item.get('evidence', {}).get('breadcrumbs', '')).split('›')
            yield asin, title, names, crumbs, table, f'{url}#sha256={digest}'
    for asin, title, group, locator in ods.execute('SELECT product_id,title,product_group,source_record_id FROM sup_snap_2006_product'):
        categories = ['Software'] if group in {'Software', 'Video Games'} else []
        yield asin, title, [], categories, 'snap_2006', locator
    for asin, title in ods.execute('SELECT product_id,title FROM sup_kaggle_product'):
        yield asin, title, [], [], 'kaggle', asin


def reconcile(base, ods_path, supplement, imdb_path, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with closing(readonly(base)) as dw, closing(readonly(ods_path)) as ods, closing(readonly(supplement)) as sup:
        classes = dict(dw.execute('SELECT product_id, classification FROM dim_product'))
        movies = dict(dw.execute('SELECT movie_id, title_type FROM dim_movie'))
        links = defaultdict(list)
        for asin, mid, rule in sup.execute("SELECT product_id,movie_id,match_rule_version FROM cm_product_movie WHERE mapping_status='confirmed'"):
            if asin in classes and mid in movies:
                links[asin].append((mid, movies[mid], f'classmate:{rule}:{asin}:{mid}'))
        added_ods = []
        for asin, imdb, locator in ods.execute("""
            SELECT p.product_id,m.imdb_id,p.source_record_id FROM current_product_movie p JOIN movie m USING(movie_id)
            WHERE p.match_status='confirmed' AND p.relation_type='edition_of' AND m.imdb_id IS NOT NULL
        """):
            if asin in classes:
                added_ods.append((asin, imdb, locator))
        # Use exact same-title and verified same-work credit. Extra competing
        # titles, including TV titles, can veto automatic links.
        people = defaultdict(set)
        for mid, name in dw.execute("""
            SELECT b.movie_id,p.canonical_name FROM bridge_movie_person b JOIN dim_person p USING(person_id)
            WHERE b.role IN ('cast','director')
        """):
            if name:
                people[mid].add(key_text(name))
        records = defaultdict(list)
        coverage = defaultdict(set)
        non_feature = defaultdict(dict)
        keys = set()
        for asin, title, names, categories, source, locator in catalog_records(ods):
            if asin not in classes:
                continue
            coverage[asin].add(source)
            category = prior_classification(title, categories)
            if category:
                non_feature[asin].setdefault(category, (source, locator, title, categories))
            if not title or category or asin in links:
                continue
            names = {key_text(name) for name in names if isinstance(name, str) and len(key_text(name).split()) >= 2}
            if names:
                key = candidate_title_key(title)
                if key:
                    keys.add(key)
                    records[asin].append((key, title, names, source, locator))
        # Include ODS works even when their product title was not encountered.
        for imdb, title, original in ods.execute('SELECT imdb_id,title,original_title FROM movie WHERE imdb_id IS NOT NULL'):
            keys.update(key_text(value) for value in (title, original) if value)
        print(f'Catalog: {len(coverage):,} ASINs, {len(keys):,} corroboration title keys', flush=True)
        by_title, imdb_types = imdb_title_candidates(imdb_path, keys)
        for asin, imdb, locator in added_ods:
            if imdb in imdb_types:
                links[asin].append((f'imdb:{imdb}', imdb_types[imdb], f'ods:{locator}'))
        for asin, candidates in records.items():
            if links.get(asin):
                continue
            for key, raw_title, names, source, locator in candidates:
                ids = by_title.get(key, set())
                if len(ids) != 1:
                    continue
                imdb, = ids
                mid = f'imdb:{imdb}'
                overlap = sorted(people[mid] & names)
                if overlap:
                    details = json.dumps({'source': source, 'locator': locator, 'product_title': raw_title,
                                          'same_work_credits': overlap, 'imdb_id': imdb}, ensure_ascii=False)
                    links[asin].append((mid, imdb_types[imdb], details))
        changes = Counter()
        reasons = Counter()
        with sqlite3.connect(output) as target:
            target.execute("""CREATE TABLE decision (
                product_id TEXT PRIMARY KEY, old_classification TEXT, classification TEXT NOT NULL,
                movie_id TEXT, reason TEXT NOT NULL, sources_json TEXT NOT NULL, evidence_json TEXT NOT NULL,
                rule_version TEXT NOT NULL)""")
            def rows():
                for asin, old in sorted(classes.items()):
                    candidates, signals = links.get(asin, []), non_feature.get(asin, {})
                    # A release label is weaker than an existing confirmed
                    # work identity. Preserve possible contradictions for review.
                    category, mid, reason = movie_decision(old, candidates, set(signals))
                    if old != category:
                        changes[f'{old}->{category}'] += 1
                    reasons[reason] += 1
                    yield (asin, old, category, mid, reason, json.dumps(sorted(coverage.get(asin, []))),
                           json.dumps({'work_candidates': sorted(set(candidates)), 'product_signals': signals},
                                      ensure_ascii=False), VERSION)
            target.executemany('INSERT INTO decision VALUES (?,?,?,?,?,?,?,?)', rows())
            target.execute('CREATE INDEX decision_movie ON decision(movie_id) WHERE movie_id IS NOT NULL')
        print(json.dumps({'classification_changes': changes, 'reasons': reasons}, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--ods', type=Path, default=ODS)
    parser.add_argument('--supplement', type=Path, default=SUP)
    parser.add_argument('--imdb', type=Path, default=ODS.parent / 'raw/title.basics.tsv.gz')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    reconcile(args.base, args.ods, args.supplement, args.imdb, args.output)
