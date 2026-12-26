"""Resolve catalogue products using title AND independently credited people.

This is rule-based, source-backed identity evidence, not human accuracy labels.
All exact-title competitors (including TV and shorts) participate in ambiguity
checks. The generic UCSD brand field is never assumed to mean an actor: only
an exact full name independently credited for that work supplies corroboration.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import itertools
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amazon_etl.entities import canonical, key_text
from amazon_etl.imdb import candidate_title_key
from scripts.build_real_evidence import (ACQUIRED, UCSD_URL, IMDB_ROOT,
    EmbeddedDetails, file_sha, read_tsv, record_provenance, write_json)

HEADERS = {
    'title.basics.tsv.gz': ['tconst','titleType','primaryTitle','originalTitle','isAdult','startYear','endYear','runtimeMinutes','genres'],
    'name.basics.tsv.gz': ['nconst','primaryName','birthYear','deathYear','primaryProfession','knownForTitles'],
    'title.principals.tsv.gz': ['tconst','ordering','nconst','category','job','characters'],
    'title.crew.tsv.gz': ['tconst','directors','writers'],
}
POLICY = ('Exact individual product title (only documented carrier suffix removed), '
          'plus an exact full person name independently credited in this work; '
          'all exact-title works participate in ambiguity checks. Accept only one '
          'matching tconst, official titleType=movie, and year not later than the '
          'first review year. A brand value alone never supplies a role or an ID.')


def usable_name(value):
    return isinstance(value, str) and len(key_text(value).split()) >= 2


def excluded_product(title, categories):
    text = title + ' | ' + ' | '.join(str(c) for c in categories)
    return bool(re.search(r'\b(?:complete|entire)\s+(?:series|season)|\bseason\s*\d+|'
                          r'\b(?:trilogy|box set|collection|double feature|triple feature)\b|'
                          r'\bconcert\b|music videos? & concerts|\btelevision\b|\btv shows\b', text, re.I))


def corroboration(item, work_id, people, principals, crew):
    """Return actual same-work exact-name credits, with no fuzzy-name inference."""
    fields = item['fields']
    actor_names = {key_text(n.strip()) for n in fields.get('Actors', '').split(',') if usable_name(n)}
    director_names = {key_text(n.strip()) for n in fields.get('Directors', fields.get('Director', '')).split(',') if usable_name(n)}
    brand = key_text(item['brand']) if usable_name(item['brand']) else None
    actors, directors = [], []
    for credit in principals.get(work_id, []):
        person = people.get(credit['nconst'])
        if not person:
            continue
        name = key_text(person['primaryName'])
        if name == brand or name in actor_names:
            actors.append({'person': person, 'credit': credit,
                           'source_field': 'brand' if name == brand else 'detail-bullets.Actors'})
    credit = crew.get(work_id)
    if credit:
        for person_id in credit['directors'].split(','):
            person = people.get(person_id)
            if person and key_text(person['primaryName']) in director_names:
                directors.append({'person': person, 'credit': credit, 'source_field': 'detail-bullets.Directors'})
    # One exact full brand name is contextual corroboration only because IMDb
    # separately proves the actor/actress role for this precise title candidate.
    strong = bool(directors or any(a['source_field'] == 'brand' for a in actors)
                  or len({a['person']['nconst'] for a in actors}) >= 2)
    return {'actors': actors, 'directors': directors} if strong else None


def choose_identity(item, candidates, people, principals, crew):
    supported = []
    for work in candidates:
        support = corroboration(item, work['tconst'], people, principals, crew)
        if support:
            supported.append((work, support))
    if len(supported) != 1:
        return None, 'ambiguous_credits' if supported else 'no_independent_credit'
    work, support = supported[0]
    if work['titleType'] != 'movie':
        return None, 'supported_work_is_not_movie'
    year = work['startYear']
    if not year.isdigit() or int(year) > item['first_review_year'] or int(year) < 1800:
        return None, 'historical_year_conflict'
    return {'work': work, 'support': support}, None


def edition_values(source, fields):
    details = source.get('details') or {}
    details = {re.sub(r'\s+', ' ', str(k)).strip(' :'): v for k,v in details.items()} if isinstance(details, dict) else {}
    combined = {**details, **fields}
    edition = {}
    for label, target in [('Format','format'),('Language','language'),('Subtitles','subtitles'),
                          ('Region','region'),('Studio','studio'),('Number of discs','disc_count'),
                          ('Run Time','runtime_raw')]:
        if combined.get(label):
            edition[target] = combined[label]
    for label in ('DVD Release Date','Blu-ray Release Date','Release Date'):
        if combined.get(label):
            edition['product_release_date_raw'] = combined[label]
            edition['product_release_date_label'] = label
            break
    if 'format' not in edition:
        match = re.search(r'\b(Blu[ -]?ray|DVD|VHS|LaserDisc)\b', html.unescape(source.get('title', '')), re.I)
        if match:
            edition['format'] = match[1]
    return edition


def edition_differences(left, right):
    """Ignore field ordering, casing and differing levels of audio detail.

    'English (Dolby 2.0)' versus 'English' does not establish a different
    language edition. Preserve both original fields, but count only differences
    in the explicit language/subtitle sets or concrete carrier/edition values.
    """
    differences, basis = {}, {}
    for key in ('format', 'language', 'subtitles', 'region', 'disc_count', 'product_release_date_raw'):
        if not left.get(key) or not right.get(key):
            continue
        def normalized(value):
            value = html.unescape(str(value))
            if key in ('language', 'subtitles'):
                value = re.sub(r'\([^)]*\)', '', value)
                return sorted({key_text(part) for part in value.split(',') if key_text(part)})
            return key_text(value)
        a, b = normalized(left[key]), normalized(right[key])
        if a and b and a != b:
            differences[key] = [left[key], right[key]]
            basis[key] = [a, b]
    return differences, basis


def export_examples(accepted, output_dir):
    grouped = defaultdict(list)
    for item in accepted:
        grouped[item['imdb_id']].append(item)
    pairs = []
    for group in grouped.values():
        for left, right in itertools.combinations(group, 2):
            differences, basis = edition_differences(left['edition'], right['edition'])
            pairs.append({'left':left,'right':right,'edition_differences':differences,
                          'edition_difference_basis':basis,
                          'expected_identity':'same_work','verification_origin':'agent_verified','human_annotation':False,
                          'edition_difference_verified':bool(differences),
                          'reason':'Distinct ASINs independently resolve by exact title and same-work people to the same official movie; retain all edition metadata separately.'})
    examples = sorted(pairs,key=lambda p:(not p['edition_difference_verified'],p['left']['product_id'],p['right']['product_id']))
    versions = [p for p in examples if p['edition_difference_verified']]
    # The full 81-pair audit is small; retain every pair instead of presenting
    # a truncated sample as the exhaustive candidate population.
    write_json(output_dir/'agent_verified_examples.json',{'policy':POLICY,'movie_cross_asin_same_work':examples,
               'movie_cross_version_same_work':versions,'human_annotation':False})
    return {'cross_asin_pairs':len(pairs),'cross_version_pairs':len(versions),
            'cross_version_distinct_works':len({p['left']['imdb_id'] for p in versions})}


def build(raw_dir, db_path, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True) as db:
        db.execute('PRAGMA cache_size=-65536')
        first_reviews = {asin: datetime.fromtimestamp(timestamp, timezone.utc).year
                         for asin,timestamp in db.execute('SELECT product_id,MIN(review_time) FROM review NOT INDEXED GROUP BY product_id')}
    print(canonical({'stage':'inventory','products':len(first_reviews)}), flush=True)
    products, keys, target_names = [], set(), set()
    counts = Counter()
    meta_path = raw_dir/'meta_Movies_and_TV.json.gz'
    meta_hash = file_sha(meta_path)
    with gzip.open(meta_path, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            counts['metadata_records'] += 1
            row = json.loads(raw)
            asin = row.get('asin')
            if asin not in first_reviews:
                continue
            counts['inventory_metadata_records'] += 1
            title = html.unescape(str(row.get('title') or '')).strip()
            if not title or excluded_product(title, row.get('category') or []):
                continue
            fields = {}
            descriptions = row.get('description') or []
            for description in descriptions if isinstance(descriptions,list) else [descriptions]:
                if isinstance(description,str) and 'detail-bullets' in description:
                    parser = EmbeddedDetails(); parser.feed(description)
                    # A detail block for another ASIN cannot corroborate this product.
                    if parser.fields.get('ASIN') == asin and len(parser.fields) > len(fields):
                        fields = parser.fields
            item = {'product_id':asin,'product_title':title,'brand':str(row.get('brand') or ''),
                    'fields':fields,'edition':edition_values(row, fields),
                    'record_number':number,'source_file_sha256':meta_hash,
                    'raw_record_sha256':hashlib.sha256(raw).hexdigest(),
                    'first_review_year':first_reviews[asin]}
            names = [item['brand']]
            for label in ('Actors','Director','Directors'):
                names.extend(fields.get(label,'').split(','))
            names = [key_text(name) for name in names if usable_name(name)]
            if not names:
                continue
            products.append(item)
            keys.add(candidate_title_key(title)); target_names.update(names)
    print(canonical({'stage':'metadata','eligible_records':len(products),'title_keys':len(keys),'person_names':len(target_names)}), flush=True)
    manifests = {}
    def scan(name):
        path = raw_dir/name
        source_hash = file_sha(path); n = 0
        for number,raw,row in read_tsv(path, HEADERS[name]):
            n += 1
            yield number,raw,row,source_hash
        manifests[name] = {'path':str(path.resolve()),'url':IMDB_ROOT+name,
                           'bytes':path.stat().st_size,'sha256':source_hash,'records':n,
                           'gzip_crc_valid':True,'utf8_valid':True,'header_valid':True}
        print(canonical({'stage':name,'records':n}), flush=True)
    by_title, works = defaultdict(set), {}
    for number,raw,row,digest in scan('title.basics.tsv.gz'):
        matched = {key_text(row['primaryTitle']), key_text(row['originalTitle'])} & keys
        if matched:
            works[row['tconst']] = record_provenance(raw_dir/'title.basics.tsv.gz',number,raw,row,digest)
            for key in matched:
                by_title[key].add(row['tconst'])
    crew, director_ids = {}, set()
    for number,raw,row,digest in scan('title.crew.tsv.gz'):
        if row['tconst'] in works:
            crew[row['tconst']] = record_provenance(raw_dir/'title.crew.tsv.gz',number,raw,row,digest)
            director_ids.update(row['directors'].split(','))
    people = {}
    for number,raw,row,digest in scan('name.basics.tsv.gz'):
        if row['nconst'] in director_ids or key_text(row['primaryName']) in target_names:
            people[row['nconst']] = record_provenance(raw_dir/'name.basics.tsv.gz',number,raw,row,digest)
    principals = defaultdict(list)
    for number,raw,row,digest in scan('title.principals.tsv.gz'):
        if row['tconst'] in works and row['nconst'] in people and row['category'] in ('actor','actress'):
            principals[row['tconst']].append(record_provenance(raw_dir/'title.principals.tsv.gz',number,raw,row,digest))
    accepted_by_asin = defaultdict(list)
    rejections = Counter()
    for item in products:
        candidates = [works[t] for t in sorted(by_title[candidate_title_key(item['product_title'])])]
        result, reason = choose_identity(item,candidates,people,principals,crew)
        if result:
            item.update(imdb_id=result['work']['tconst'],imdb_work_evidence=result['work'],support=result['support'])
            accepted_by_asin[item['product_id']].append(item)
        else:
            rejections[reason] += 1
    accepted = []
    for asin,group in sorted(accepted_by_asin.items()):
        if len({r['imdb_id'] for r in group}) != 1:
            rejections['conflicting_metadata_records'] += 1
        else:
            accepted.append(max(group, key=lambda r:(len(r['edition']),len(r['support']['directors']),-r['record_number'])))
    selected = {r['record_number']:r for r in accepted}
    snapshots = output_dir/'snapshots'; snapshots.mkdir(exist_ok=True)
    normalized = []
    with gzip.open(meta_path,'rb') as stream:
        for number,raw in enumerate(stream,1):
            item = selected.get(number)
            if not item:
                continue
            source = json.loads(raw); work = item['imdb_work_evidence']; support = item['support']
            snapshot = snapshots/(item['product_id']+'.ucsd.json'); snapshot.write_bytes(raw)
            basics = snapshots/(item['product_id']+'.imdb.tsv'); basics.write_text(work['raw_tsv']+'\n',encoding='utf8',newline='\n')
            base = {'product_id':item['product_id'],'classification':'movie','imdb_id':item['imdb_id'],
                    'verification_origin':'agent_verified','human_annotation':False,
                    'classification_evidence':[POLICY],
                    'identity_evidence':{'policy':POLICY,'metadata':item,'competing_title_ids':sorted(by_title[candidate_title_key(item['product_title'])])}}
            metadata = {'title':item['product_title'],'brand':item['brand'],'edition':item['edition'],
                        'classification_evidence':base['classification_evidence']}
            normalized.append({**base,'source_id':'ucsd2018:catalog:'+item['product_id'],
                               'source_kind':'ucsd_amazon_metadata','url':UCSD_URL,
                               'snapshot_path':str(snapshot.resolve()),'snapshot_sha256':item['raw_record_sha256'],
                               'acquired_at':ACQUIRED,'record_locator':f"line:{number};file_sha256:{meta_hash}",
                               'title':item['product_title'],'edition':item['edition'],'metadata_json':metadata})
            credits = {}
            for key in ('actors','directors'):
                credits[key] = [{'name':s['person']['primaryName'],'external_id':s['person']['nconst'],
                                 'dependencies':[s['person'],s['credit']], 'identity_basis':s}
                                for s in support[key]]
            # Once work identity is established, all official directors can be
            # supplied by the independent crew/name rows, even if UCSD omits them.
            official_directors = []
            if work['tconst'] in crew:
                crew_row = crew[work['tconst']]
                for person_id in crew_row['directors'].split(','):
                    person = people.get(person_id)
                    if person:
                        official_directors.append({'name':person['primaryName'],'external_id':person_id,
                                                   'dependencies':[crew_row,person]})
            official_work = {'imdb_id':work['tconst'],'title':work['primaryTitle'],
                             'original_title':None if work['originalTitle']=='\\N' else work['originalTitle'],
                             'release_year':int(work['startYear']),'genres':[] if work['genres']=='\\N' else work['genres'].split(','),
                             'directors':official_directors,'cast':credits['actors'],
                             'field_evidence':{'title':work,'release_year':work,'genres':work,
                                               'directors':official_directors,'cast':support['actors']}}
            normalized.append({**base,'source_id':'imdb:catalog:'+item['product_id'],
                               'source_kind':'imdb_dataset','url':work['source_url'],
                               'snapshot_path':str(basics.resolve()),'snapshot_sha256':work['raw_record_sha256'],
                               'acquired_at':datetime.fromtimestamp((raw_dir/'title.basics.tsv.gz').stat().st_mtime,timezone.utc).isoformat(),
                               'record_locator':f"line:{work['record_number']};file_sha256:{work['source_file_sha256']}",
                               'movies':[official_work]})
    (output_dir/'normalized.catalog_evidence.jsonl').write_text(''.join(canonical(r)+'\n' for r in normalized),encoding='utf8')
    pair_counts = export_examples(accepted, output_dir)
    write_json(output_dir/'source_manifests.json',manifests)
    write_json(output_dir/'accepted_products.json',accepted)
    summary = {**counts,'accepted_products':len(accepted),'accepted_works':len({r['imdb_id'] for r in accepted}),
               **pair_counts,
               'normalized_records':len(normalized),'rejections':dict(rejections),
               'verification_origin':'agent_verified','human_annotation':False,'policy':POLICY,
               'metadata_sha256':meta_hash,'production_integrated':False}
    write_json(output_dir/'summary.json',summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw-dir',type=Path,default=Path('D:/datasets/amazon-movie-etl-entity-lineage/raw'))
    parser.add_argument('--db',type=Path,default=Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite'))
    parser.add_argument('--output-dir',type=Path,default=Path('reports/catalog_evidence'))
    args = parser.parse_args()
    print(json.dumps(build(args.raw_dir,args.db,args.output_dir),ensure_ascii=False,indent=2))
