"""Build traceable agent-reviewed examples and UNLABELLED human queues.

No queue row is a human annotation. No source title match alone links products.
Run from repository root; full raw source files stay outside the repository.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import itertools
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amazon_etl.entities import canonical, key_text, stable
from amazon_etl.imdb import candidate_title_key

ACQUIRED = '2026-10-24T15:47:33+00:00'  # recorded real download manifest, never source publication time

UCSD_URL = 'https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/metaFiles2/meta_Movies_and_TV.json.gz'
IMDB_ROOT = 'https://datasets.imdbws.com/'


class EmbeddedDetails(HTMLParser):
    """Only detail-bullets, never related videos, recommendations or reviews."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.depth = 0
        self.li = None
        self.fields = {}
        self.links = []
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'div' and attrs.get('id') == 'detail-bullets':
            self.active, self.depth = True, 1
            return
        if not self.active:
            return
        if tag == 'div':
            self.depth += 1
        if tag == 'li':
            self.li = []
        if tag == 'a' and attrs.get('href', '').startswith(('https://www.imdb.com/title/', 'http://www.imdb.com/title/')):
            self.anchor = {'href': attrs['href'], 'text': []}

    def handle_data(self, data):
        if self.active and self.li is not None:
            self.li.append(data)
        if self.active and self.anchor is not None:
            self.anchor['text'].append(data)

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag == 'a' and self.anchor:
            self.anchor['text'] = ''.join(self.anchor['text']).strip()
            self.links.append(self.anchor)
            self.anchor = None
        if tag == 'li' and self.li is not None:
            text = ' '.join(' '.join(self.li).split())
            if ':' in text:
                label, value = text.split(':', 1)
                if label in ('Actors', 'Directors', 'Director', 'Format', 'DVD Release Date',
                             'Blu-ray Release Date', 'Release Date', 'ASIN', 'Language', 'Region',
                             'Run Time', 'Studio', 'Number of discs'):
                    self.fields[label] = value.strip()
            self.li = None
        if tag == 'div':
            self.depth -= 1
            if self.depth <= 0:
                self.active = False


def file_sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def scan_metadata(path):
    counts, detail_keys, fields = Counter(), Counter(), Counter()
    evidence = []
    offsets = 0
    source_hash = file_sha(path)
    with gzip.open(path, 'rb') as stream:
        for line, raw in enumerate(stream, 1):
            start, offsets = offsets, offsets + len(raw)
            row = json.loads(raw)
            counts['records'] += 1
            for key, value in row.items():
                if value not in ('', None, [], {}):
                    fields[key] += 1
            if isinstance(row.get('details'), dict):
                counts['details_dict_records'] += 1
                for key, value in row['details'].items():
                    if value not in ('', None, [], {}):
                        detail_keys[key] += 1
            descriptions = row.get('description', [])
            if not isinstance(descriptions, list):
                descriptions = [descriptions]
            any_director = any_actor = any_link = False
            extracted = []
            for position, description in enumerate(descriptions):
                if not isinstance(description, str):
                    continue
                if re.search(r'\bdirected by\b', description, re.I):
                    counts['description_directed_by_occurrences'] += 1
                if 'detail-bullets' not in description:
                    continue
                parser = EmbeddedDetails()
                parser.feed(description)
                if parser.fields or parser.links:
                    extracted.append({'description_index': position, 'fields': parser.fields, 'links': parser.links})
                    any_director |= bool(parser.fields.get('Directors') or parser.fields.get('Director'))
                    any_actor |= bool(parser.fields.get('Actors'))
                    any_link |= bool(parser.links)
            counts['embedded_director_records'] += any_director
            counts['embedded_actor_records'] += any_actor
            counts['embedded_imdb_link_records'] += any_link
            if not any_link:
                continue
            for extracted_record in extracted:
                fields_here = extracted_record['fields']
                # Detail-bullets must prove the ASIN being described, independently
                # of nearby recommendation links or an IMDb link's anchor text.
                embedded_asin = fields_here.get('ASIN', '').strip()
                for link in extracted_record['links']:
                    found = re.search(r'/title/(tt\d{5,12})(?:/|$)', link['href'])
                    if not found:
                        continue
                    evidence.append({'product_id': row['asin'], 'product_title': html.unescape(row.get('title', '')),
                                     'imdb_id': found[1], 'embedded_asin': embedded_asin,
                                     'asin_correspondence': embedded_asin == row['asin'],
                                     'imdb_anchor_text': link['text'], 'imdb_link': link['href'],
                                     'fields': fields_here, 'description_index': extracted_record['description_index'],
                                     'embedded_html_sha256': hashlib.sha256(descriptions[extracted_record['description_index']].encode('utf-8')).hexdigest(),
                                     'source_url': UCSD_URL, 'source_file_sha256': source_hash,
                                     'record_number': line, 'raw_start_offset': start, 'raw_end_offset': offsets,
                                     'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
                                     'verification_origin': 'agent_verified', 'human_annotation': False})
    return {'counts': dict(counts), 'nonempty_fields': dict(fields), 'nonempty_details_keys': dict(detail_keys),
            'source_url': UCSD_URL, 'source_path': str(path), 'source_sha256': source_hash,
            'gzip_crc_valid': True, 'scope': 'Complete real metadata file. Embedded HTML extraction is limited to detail-bullets and independently checks ASIN.',
            'verification_origin': 'agent_verified', 'human_annotation': False}, evidence


def read_tsv(path, expected_header):
    with gzip.open(path, 'rb') as stream:
        actual = stream.readline().decode('utf-8').rstrip('\r\n').split('\t')
        if actual != expected_header:
            raise ValueError(f'Unexpected TSV header in {path}')
        for number, raw in enumerate(stream, 2):
            cols = raw.decode('utf-8').rstrip('\r\n').split('\t')
            if len(cols) != len(expected_header):
                raise ValueError(f'Unexpected TSV column count in {path}:{number}')
            yield number, raw, dict(zip(expected_header, cols))


def record_provenance(path, number, raw, row, source_hash):
    return {**row, 'source_url': IMDB_ROOT + Path(path).name, 'source_file_sha256': source_hash,
            'record_number': number, 'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
            'raw_tsv': raw.decode('utf-8').rstrip('\r\n')}


def _fold_person_tokens(name: str) -> list[str]:
    value = unicodedata.normalize('NFKD', name)
    value = ''.join(char for char in value if not unicodedata.combining(char))
    return re.findall(r'[a-z0-9]+', value.casefold())


def _edit_distance_at_most_two(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 2:
        return False
    previous = list(range(len(right) + 1))
    for i, char_left in enumerate(left, 1):
        current = [i]
        for j, char_right in enumerate(right, 1):
            current.append(min(current[-1] + 1, previous[j] + 1,
                               previous[j - 1] + (char_left != char_right)))
        previous = current
    return previous[-1] <= 2


def person_alias_relation(source_name: str, canonical_name: str) -> str | None:
    """Generate only transparent variants; identity still needs same-work nconst."""
    source = _fold_person_tokens(source_name)
    canonical_name_tokens = _fold_person_tokens(canonical_name)
    if not source or not canonical_name_tokens:
        return None
    if source == canonical_name_tokens:
        # A missing accent is a source spelling variant, but case/punctuation
        # changes alone are not substantive alias examples. The caller still
        # requires exactly one actor/actress ID within the verified same work.
        a = unicodedata.normalize('NFC', source_name).casefold()
        b = unicodedata.normalize('NFC', canonical_name).casefold()
        accents_a = [c for c in unicodedata.normalize('NFD', a) if unicodedata.combining(c)]
        accents_b = [c for c in unicodedata.normalize('NFD', b) if unicodedata.combining(c)]
        return 'diacritic_spelling_variant' if accents_a != accents_b else None
    if len(source) == len(canonical_name_tokens) and sorted(source) == sorted(canonical_name_tokens):
        return 'same_tokens_reordered'
    if len(source) < len(canonical_name_tokens) and set(source) < set(canonical_name_tokens) and len(source) >= 2:
        return 'canonical_name_adds_qualifier_tokens'
    if len(source) != len(canonical_name_tokens):
        return None
    different = [(left, right) for left, right in zip(source, canonical_name_tokens) if left != right]
    if len(different) != 1:
        return None
    left, right = different[0]
    if min(len(left), len(right)) < 5:
        return None
    return 'single_token_spelling_variant' if _edit_distance_at_most_two(left, right) else None


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def normalize_real_evidence(validated, raw_path: Path, raw_dir: Path, output_dir: Path):
    """Export separate-source canonical evidence, preserving exact original HTML.

    The UCSD row asserts only fields actually in UCSD; the separate official
    IMDb row supplies year/genres/director IDs. Cast IDs are attached only when
    a unique same-work actor/actress principal supports the normalized name.
    """
    selected = defaultdict(list)
    for item in validated:
        selected[item['record_number']].append(item)
    exact = {}
    with gzip.open(raw_path, 'rb') as stream:
        for line, raw in enumerate(stream, 1):
            if line in selected:
                exact[line] = raw
    evidence_dir = output_dir / 'snapshots'
    evidence_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    snapshots = {}
    ucsd_snapshot_dir=output_dir.parent/'real_source_snapshots'
    ucsd_snapshot_dir.mkdir(parents=True,exist_ok=True)
    for item in validated:
        raw = exact[item['record_number']]
        source = json.loads(raw)
        description = source['description'][item['description_index']]
        html_path = evidence_dir / (item['product_id'] + '.detail-bullets.html')
        html_path.write_bytes(description.encode('utf-8'))
        record_path = evidence_dir / (item['product_id'] + '.raw-record.json')
        record_path.write_bytes(raw)
        official = item['imdb_work_evidence']
        snapshots.setdefault(item['product_id'], {})['ucsd'] = str(record_path.resolve())
        basics_snapshot = evidence_dir / (item['product_id'] + '.imdb-basics.tsv')
        basics_snapshot.write_text(official['raw_tsv'] + '\n', encoding='utf-8', newline='\n')
        snapshots[item['product_id']]['imdb_basics'] = str(basics_snapshot.resolve())
        fields = item['fields']
        directors = []
        aligned = {key_text(a['source_name']): a for a in item['verified_director_alignments']}
        for name in [n.strip() for n in fields.get('Directors', fields.get('Director', '')).split(',') if n.strip()]:
            credit = {'name': name}
            if key_text(name) in aligned:
                alignment = aligned[key_text(name)]
                credit.update(external_id=alignment['external_id'], identity_basis=alignment,
                              dependencies=[alignment['imdb_crew_evidence'], alignment['imdb_person_evidence']])
            directors.append(credit)
        actor_alignments = {key_text(a['source_name']): a for a in item.get('verified_actor_alignments', [])}
        cast = []
        for name in [n.strip() for n in fields.get('Actors', '').split(',') if n.strip()]:
            credit = {'name': name}
            if key_text(name) in actor_alignments:
                alignment = actor_alignments[key_text(name)]
                credit.update(external_id=alignment['external_id'], identity_basis=alignment,
                              dependencies=[alignment['imdb_principal_evidence'], alignment['imdb_person_evidence']])
            cast.append(credit)
        edition = {}
        for label, field in [('Format','format'),('Language','language'),('Region','region'),('Studio','studio'),('Number of discs','disc_count')]:
            if fields.get(label):
                edition[field] = fields[label]
        for label in ('DVD Release Date', 'Blu-ray Release Date', 'Release Date'):
            if fields.get(label):
                edition['product_release_date_raw'] = fields[label]
                try:
                    edition['product_release_date'] = datetime.strptime(fields[label], '%B %d, %Y').date().isoformat()
                except ValueError:
                    pass
                edition['product_release_date_label'] = label
                break
        base = {'product_id':item['product_id'],'classification':'movie','imdb_id':item['imdb_id'],
                'verification_origin':'agent_verified','human_annotation':False,
                'classification_evidence':['explicit detail-bullets product IMDb link','matching ASIN in same HTML scope',
                    'IMDb official titleType=movie','exact individual title after carrier suffix removal','collection/series exclusion'],
                'identity_evidence':{'ucsd':item,'policy':'Explicit work link establishes product/work identity; director IDs require work membership plus exact credited name; cast IDs require a unique same-work actor/actress principal with a conservative name-shape match.'}}
        gz_member=ucsd_snapshot_dir/(item['raw_record_sha256']+'.json.gz')
        with gzip.open(gz_member,'wb') as compressed:
            compressed.write(raw)
        rows.append({**base,'source_id':'ucsd2018:embedded:'+item['product_id'],
                     'source_kind':'ucsd_amazon_metadata','url':UCSD_URL,'snapshot_sha256':item['raw_record_sha256'],
                     'snapshot_path':str(record_path.resolve()),'compressed_archive_member_path':str(gz_member.resolve()),'acquired_at':ACQUIRED,
                     'record_locator':f"line:{item['record_number']};file_sha256:{item['source_file_sha256']};description[{item['description_index']}];detail-bullets",
                     'html_evidence_path':str(html_path.resolve()),'html_evidence_sha256':item['embedded_html_sha256'],
                     'metadata_json':{'title':html.unescape(source.get('title','')).strip(),'classification_evidence':base['classification_evidence'],'edition':edition,'directors':directors,'cast':cast},
                     'title':html.unescape(source.get('title','')).strip(),
                     'directors':directors,'cast':cast,'edition':edition})
        imdb_directors=[]
        for alignment in item['verified_director_alignments']:
            imdb_directors.append({'name':alignment['canonical_name'],'external_id':alignment['external_id'],
                                   'identity_basis':alignment,
                                   'dependencies':[alignment['imdb_crew_evidence'],alignment['imdb_person_evidence']]})
        imdb_cast = [{'name': a['canonical_name'], 'external_id': a['external_id'],
                      'identity_basis': a,
                      'dependencies': [a['imdb_principal_evidence'], a['imdb_person_evidence']]}
                     for a in item.get('verified_actor_alignments', [])]
        # Canonical metadata values each come from an actual source row; year
        # remains year-only and cannot become a fabricated January 1 date.
        official_work = {'imdb_id':item['imdb_id'],
                        'title':official['primaryTitle'],'original_title':None if official['originalTitle']=='\\N' else official['originalTitle'],
                        'release_year':int(official['startYear']) if official['startYear'].isdigit() else None,
                        'genres':[] if official['genres']=='\\N' else official['genres'].split(','),
                        'directors':imdb_directors,'cast':imdb_cast,
                        'field_evidence':{'title':official,'original_title':official,'release_year':official,'genres':official,
                                          'directors':item['verified_director_alignments'],
                                          'cast':item.get('verified_actor_alignments', [])}}
        rows.append({**base,'source_id':'imdb:work:'+item['imdb_id']+':product:'+item['product_id'],
                     'source_kind':'imdb_dataset','url':IMDB_ROOT+'title.basics.tsv.gz',
                     'snapshot_sha256':official['raw_record_sha256'],'acquired_at':datetime.fromtimestamp((raw_dir/'title.basics.tsv.gz').stat().st_mtime,timezone.utc).isoformat(),
                     'snapshot_path':str(basics_snapshot.resolve()),
                     'record_locator':f"line:{official['record_number']};file_sha256:{official['source_file_sha256']}",
                     # IMDb names a work, not the particular Amazon carrier.
                     # Keep its title out of the product-title candidate pool.
                     'movies':[official_work]})
    write_json(output_dir/'snapshot_index.json', snapshots)
    (output_dir/'normalized.real_evidence.jsonl').write_text(''.join(canonical(r)+'\n' for r in rows),encoding='utf-8')
    return {'normalized_records':len(rows),'normalized_product_count':len(validated),'exact_html_snapshots':len(validated),
            'production_integration_executed':False,
            'cast_external_ids_assigned':sum(len(item.get('verified_actor_alignments', [])) for item in validated)}


def build(raw_dir: Path, output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    profile, products = scan_metadata(raw_dir / 'meta_Movies_and_TV.json.gz')
    write_json(output_dir.parent / 'source_metadata_profile.json', profile)
    basics_path = raw_dir / 'title.basics.tsv.gz'
    basics_hash = file_sha(basics_path)
    wanted = {p['imdb_id'] for p in products}
    titles, homonyms = {}, defaultdict(list)
    movie_queue_groups = set()
    basics_header = ['tconst', 'titleType', 'primaryTitle', 'originalTitle', 'isAdult', 'startYear', 'endYear', 'runtimeMinutes', 'genres']
    total = 0
    for number, raw, row in read_tsv(basics_path, basics_header):
        total += 1
        if row['tconst'] in wanted:
            titles[row['tconst']] = record_provenance(basics_path, number, raw, row, basics_hash)
        # The queue contains real homonym works with independent identifiers.
        # It is unlabelled regardless of the algorithm's suggested category.
        if row['titleType'] == 'movie' and row['startYear'].isdigit() and int(row['startYear']) <= 2012:
            title_key = key_text(row['primaryTitle'])
            if (title_key in homonyms or len(homonyms) < 100000) and len(homonyms[title_key]) < 3:
                homonyms[title_key].append(record_provenance(basics_path, number, raw, row, basics_hash))
    validated, exclusions = [], []
    for product in products:
        official = titles.get(product['imdb_id'])
        reasons = []
        if not product['asin_correspondence']:
            reasons.append('embedded_asin_not_confirmed')
        if not official:
            reasons.append('id_not_in_current_imdb_snapshot')
        elif official['titleType'] != 'movie':
            reasons.append('imdb_type_' + official['titleType'])
        elif candidate_title_key(product['product_title']) not in {candidate_title_key(official['primaryTitle']), candidate_title_key(official['originalTitle'])}:
            reasons.append('product_title_does_not_equal_individual_linked_work_title_after_carrier_suffix_removal')
        # Explicit link proves a relation only for individual works, not box sets.
        if re.search(r'\b(collection|trilogy|double feature|triple feature|box set|season|complete series)\b|\s/\s', product['product_title'], re.I):
            reasons.append('collection_or_series_requires_component_evidence')
        anchor = product['imdb_anchor_text'].casefold()
        if 'on imdb' not in anchor:
            reasons.append('unexpected_imdb_anchor')
        result = {**product, 'imdb_work_evidence': official, 'verification_status': 'excluded' if reasons else 'agent_verified_explicit_product_link'}
        if reasons:
            exclusions.append({**result, 'exclusion_reasons': reasons})
        else:
            validated.append(result)
    # Downloaded crew/name files are scanned in full; only relevant records are retained.
    needed_titles = {p['imdb_id'] for p in validated}
    crew, names = {}, {}
    manifests = []
    crew_path = raw_dir / 'title.crew.tsv.gz'
    crew_hash = file_sha(crew_path)
    crew_total = 0
    people_needed = set()
    for number, raw, row in read_tsv(crew_path, ['tconst', 'directors', 'writers']):
        crew_total += 1
        if row['tconst'] in needed_titles:
            crew[row['tconst']] = record_provenance(crew_path, number, raw, row, crew_hash)
            if row['directors'] != '\\N':
                people_needed.update(row['directors'].split(','))
    principals_path = raw_dir / 'title.principals.tsv.gz'
    principals_hash = file_sha(principals_path)
    principals_total = 0
    principals_by_work = defaultdict(list)
    for number, raw, row in read_tsv(principals_path,
                                     ['tconst', 'ordering', 'nconst', 'category', 'job', 'characters']):
        principals_total += 1
        if row['tconst'] in needed_titles and row['category'] in ('actor', 'actress'):
            principal = record_provenance(principals_path, number, raw, row, principals_hash)
            principals_by_work[row['tconst']].append(principal)
            people_needed.add(row['nconst'])
    name_path = raw_dir / 'name.basics.tsv.gz'
    name_hash = file_sha(name_path)
    name_total = 0
    names_by_key = defaultdict(list)
    for number, raw, row in read_tsv(name_path, ['nconst', 'primaryName', 'birthYear', 'deathYear', 'primaryProfession', 'knownForTitles']):
        name_total += 1
        if row['nconst'] in people_needed:
            names[row['nconst']] = record_provenance(name_path, number, raw, row, name_hash)
        # Prefer real filmmakers with evidence of professional role. Distinct
        # nconst same-name cases populate the hard negative review queue.
        if 'director' in row['primaryProfession'].split(','):
            name_key = key_text(row['primaryName'])
            if (name_key in names_by_key or len(names_by_key) < 100000) and len(names_by_key[name_key]) < 2:
                names_by_key[name_key].append(record_provenance(name_path, number, raw, row, name_hash))
    for name, sha, total in [('title.basics.tsv.gz', basics_hash, total),
                             ('title.crew.tsv.gz', crew_hash, crew_total),
                             ('title.principals.tsv.gz', principals_hash, principals_total),
                             ('name.basics.tsv.gz', name_hash, name_total)]:
        manifests.append({'path': str(raw_dir / name), 'url': IMDB_ROOT + name, 'bytes': (raw_dir / name).stat().st_size,
                          'sha256': sha, 'records': total, 'gzip_crc_valid': True, 'utf8_valid': True, 'header_valid': True,
                          'verified_at': datetime.now(timezone.utc).isoformat(), 'tls_validation': 'curl Windows system trust; no bypass'})
    person_alignments = []
    person_alias_alignments = []
    for product in validated:
        movie_crew = crew.get(product['imdb_id'])
        product['imdb_crew_evidence'] = movie_crew
        matches = []
        if movie_crew and movie_crew['directors'] != '\\N':
            source_names = [n.strip() for n in product['fields'].get('Directors', product['fields'].get('Director', '')).split(',') if n.strip()]
            for nm in movie_crew['directors'].split(','):
                official_person = names.get(nm)
                if not official_person:
                    continue
                for source_name in source_names:
                    if key_text(source_name) == key_text(official_person['primaryName']):
                        match = {'product_id': product['product_id'], 'imdb_id': product['imdb_id'], 'source_name': source_name,
                                 'external_id': nm, 'canonical_name': official_person['primaryName'],
                                 'ucsd_evidence': {k: product[k] for k in ('source_url', 'source_file_sha256', 'record_number', 'raw_record_sha256', 'description_index')},
                                 'imdb_crew_evidence': movie_crew, 'imdb_person_evidence': official_person,
                                 'verification_origin': 'agent_verified', 'human_annotation': False,
                                 'reason': 'Explicit product IMDb work link + exact same director name within official work-director relation; name alone was not used.'}
                        matches.append(match)
                        person_alignments.append(match)
        product['verified_director_alignments'] = matches
        actor_matches = []
        source_actor_names = [n.strip() for n in product['fields'].get('Actors', '').split(',') if n.strip()]
        same_work_actors = principals_by_work.get(product['imdb_id'], [])
        for source_name in source_actor_names:
            possible = []
            for principal in same_work_actors:
                official_person = names.get(principal['nconst'])
                if not official_person:
                    continue
                relation = person_alias_relation(source_name, official_person['primaryName'])
                if relation:
                    possible.append((principal, official_person, relation))
            distinct = {entry[0]['nconst'] for entry in possible}
            if len(distinct) != 1:
                continue
            principal, official_person, relation = possible[0]
            alignment = {'product_id': product['product_id'], 'imdb_id': product['imdb_id'],
                         'source_name': source_name, 'external_id': principal['nconst'],
                         'canonical_name': official_person['primaryName'],
                         'name_variant_type': relation, 'imdb_principal_evidence': principal,
                         'imdb_person_evidence': official_person,
                         'ucsd_evidence': {k: product[k] for k in ('source_url', 'source_file_sha256',
                                                                   'record_number', 'raw_record_sha256',
                                                                   'description_index')},
                         'verification_origin': 'agent_verified', 'human_annotation': False,
                         'reason': ('The UCSD product record explicitly names this actor for the linked work; '
                                    'IMDb title.principals independently credits the same nconst as actor/actress '
                                    'for this tconst, and the source/canonical names meet the recorded '
                                    'conservative name-shape rule.')}
            actor_matches.append(alignment)
            person_alias_alignments.append(alignment)
        product['verified_actor_alignments'] = actor_matches
    cross_version = []
    for imdb_id, group in itertools.groupby(sorted(validated, key=lambda p: p['imdb_id']), key=lambda p: p['imdb_id']):
        group = list({p['product_id']: p for p in group}.values())
        if len(group) > 1:
            for left, right in itertools.combinations(group, 2):
                cross_version.append({'left': left, 'right': right, 'expected_identity': 'same_work',
                                      'verification_origin': 'agent_verified', 'human_annotation': False,
                                      'reason': 'Different ASINs with explicit detail-bullets IMDb links to the same official movie identifier'})
    cross_source = [{'left': {k: p[k] for k in ('product_id', 'product_title', 'imdb_id', 'source_url', 'source_file_sha256', 'record_number', 'raw_record_sha256')},
                     'right': p['imdb_work_evidence'], 'verification_origin': 'agent_verified', 'human_annotation': False,
                     'expected_identity': 'same_work', 'reason': 'Explicit product IMDb link matches official movie tconst; cross-source identity, not a second product edition.'} for p in validated[:5]]
    movie_pairs = []
    excluded_example_products = {p['product_id'] for p in validated[:5]}
    for pair in cross_version:
        excluded_example_products.update((pair['left']['product_id'], pair['right']['product_id']))
    # 50 source/official positive candidates. These remain unlabelled for independent humans.
    for product in validated:
        if product['product_id'] in excluded_example_products:
            continue
        if len(movie_pairs) >= 50:
            break
        movie_pairs.append({'pair_id': 'movie_'+stable('source',product['product_id'],product['imdb_id'])[:20],
                            'left': {'title':product['product_title'], 'imdb_id':product['imdb_id'], 'product_id':product['product_id'],
                                     'source_evidence':{k:product[k] for k in ('source_url','source_file_sha256','record_number','raw_record_sha256','description_index','imdb_link')}},
                            'right': {'title': product['imdb_work_evidence']['primaryTitle'], 'imdb_id':product['imdb_id'],
                                      'release_year':int(product['imdb_work_evidence']['startYear']) if product['imdb_work_evidence']['startYear'].isdigit() else None,
                                      'source_evidence':product['imdb_work_evidence']},
                            'sampling_stratum':'explicit_link_cross_source'})
    negative_examples = []
    for product in exclusions:
        if any('collection' in reason or 'title_conflicts' in reason for reason in product['exclusion_reasons']):
            pair={'pair_id':'movie_'+stable('product-vs-work',product['product_id'],product['imdb_id'])[:20],
                  'left':{'title':product['product_title'],'imdb_id':product['imdb_id'],'product_id':product['product_id'],
                          'source_evidence':{k:product[k] for k in ('source_url','source_file_sha256','record_number','raw_record_sha256','imdb_link')}},
                  'right':{'title':product['imdb_work_evidence']['primaryTitle'],'imdb_id':product['imdb_id'],
                           'release_year':int(product['imdb_work_evidence']['startYear']) if product['imdb_work_evidence']['startYear'].isdigit() else None,
                           'source_evidence':product['imdb_work_evidence']},
                  'sampling_stratum':'explicit_product_work_id_but_collection_or_title_conflict'}
            negative_examples.append({**pair,'verification_origin':'agent_verified','human_annotation':False,
                                      'expected_identity':'product_does_not_equal_single_work','reason':product['exclusion_reasons']})
            if len(negative_examples)>=5:
                break
    for key, group in sorted(homonyms.items()):
        if len(group) < 2:
            continue
        left, right = group[:2]
        if left['startYear'] == right['startYear']:
            continue
        pair = {'pair_id': 'movie_'+stable(left['tconst'],right['tconst'])[:20],
                'left': {'title':left['primaryTitle'], 'original_title':left['originalTitle'],'imdb_id':left['tconst'],'release_year':int(left['startYear']), 'source_evidence':left},
                'right': {'title':right['primaryTitle'], 'original_title':right['originalTitle'],'imdb_id':right['tconst'],'release_year':int(right['startYear']), 'source_evidence':right},
                'sampling_stratum':'same_title_different_official_work_ids_and_years'}
        if len(negative_examples)<5:
            negative_examples.append({**pair,'verification_origin':'agent_verified','human_annotation':False,'expected_identity':'different_works', 'reason':'Distinct official tconst and years; same title does not establish identity.'})
            continue  # Development examples never enter the evaluation queue.
        if len(movie_pairs)<100:
            movie_pairs.append(pair)
        if len(movie_pairs)>=100 and len(negative_examples)>=5:
            break
    # At least 100 person pairs from genuine IMDb name records and work credits.
    person_pairs = []
    person_nonmerge = []
    excluded_person_ids={p['external_id'] for p in person_alignments[:5]}
    for alignment in person_alignments[5:]:
        if alignment['external_id'] in excluded_person_ids:
            continue
        if len(person_pairs)>=50:
            break
        person_pairs.append({'pair_id':'person_'+stable(alignment['product_id'],alignment['external_id'])[:20],
                             'left':{'name':alignment['source_name'],'external_id':alignment['external_id'],'product_id':alignment['product_id'],'source_evidence':alignment['ucsd_evidence']},
                             'right':{'name':alignment['canonical_name'],'external_id':alignment['external_id'],'source_evidence':alignment['imdb_person_evidence']},
                             'sampling_stratum':'explicit_work_link_director_role_and_name'})
    for key, group in sorted(names_by_key.items()):
        if len(group)<2:
            continue
        a,b=group
        pair={'pair_id':'person_'+stable(a['nconst'],b['nconst'])[:20],
              'left':{'name':a['primaryName'],'external_id':a['nconst'],'source_evidence':a},
              'right':{'name':b['primaryName'],'external_id':b['nconst'],'source_evidence':b},
              'sampling_stratum':'same_name_distinct_official_person_ids'}
        if len(person_nonmerge)<5:
            person_nonmerge.append({**pair,'verification_origin':'agent_verified','human_annotation':False,'expected_identity':'different_person_records','reason':'Distinct official nconst records; requires human review for potential upstream IMDb duplicates, never merged by name.'})
            continue  # Independent queue excludes rule-development examples.
        if len(person_pairs)<100:
            person_pairs.append(pair)
        if len(person_pairs)>=100 and len(person_nonmerge)>=5:
            break
    for kind,pairs in [('movie',movie_pairs),('person',person_pairs)]:
        for pair in pairs:
            pair.update(split='evaluation',annotation_origin='unlabelled',label=None,annotator=None,annotated_at=None,
                        evidence=None,review_status='pending_human_annotation',generated_by='agent',
                        instructions='Independently inspect all source evidence; record boolean label, human annotator/time/evidence. Exclude examples used for development and resolve disagreements before metric evaluation.')
        (output_dir/(kind+'_evaluation_queue.jsonl')).write_text(''.join(canonical(r)+'\n' for r in pairs),encoding='utf-8')
    examples={'verification_origin':'agent_verified','human_annotation':False,
              'scope':'Real source evidence examples for rule explanation only. They are not independent human evaluation labels and must not be included in acceptance metrics.',
              'movie_cross_version_same_work':cross_version,'movie_cross_source_same_work':cross_source,
              'movie_same_title_do_not_merge':negative_examples,
              'person_cross_source_same_identity':person_alignments[:5],
              'person_alias_merge_pairs':person_alias_alignments[:20],
              'person_same_name_distinct_records':person_nonmerge,
              'limitations':['This explicit-link evidence channel establishes '+str(len(cross_version))+' real movie cross-ASIN merge pair(s). Additional catalog-channel edition pairs and the combined requirement status are reported separately in reports/catalog_evidence and reports/review/assignment_review.json.',
                             'Cross-source work examples are not presented as cross-version examples.',
                             'Cast alias alignments require a unique same-work IMDb actor/actress nconst; fuzzy name candidates without that role/work link remain unresolved.',
                             'The queues are automatically assembled, unlabelled and require human independent annotation; no Precision/Recall/F1 is claimed.']}
    write_json(output_dir/'agent_verified_examples.json',examples)
    write_json(output_dir/'explicit_product_work_links.json',{'validated_movies':validated,'excluded':exclusions})
    write_json(output_dir/'source_manifests.json',manifests)
    normalization = normalize_real_evidence(validated, raw_dir/'meta_Movies_and_TV.json.gz', raw_dir, output_dir)
    summary={'metadata_profile':profile['counts'],'explicit_links':len(products),'validated_movie_products':len(validated),
             'excluded_links':len(exclusions),'cross_asin_movie_merge_pairs':len(cross_version),
             'cross_source_movie_examples':len(cross_source),'movie_nonmerge_examples':len(negative_examples),
             'person_verified_alignments':len(person_alignments),
             'person_alias_alignments':len(person_alias_alignments),'person_nonmerge_examples':len(person_nonmerge),
             'movie_evaluation_queue':len(movie_pairs),'person_evaluation_queue':len(person_pairs),
             'human_labelled_pairs':0,'evaluation_metrics':None,'data_origin':'real UCSD/IMDb source snapshots',
             'verification_origin':'agent_verified','canonical_product_mappings_written':0}
    summary.update(normalization)
    summary['queue_sampling'] = 'Deterministic convenience strata: explicit cross-source links plus title/name homonyms among first 100000 distinct historical title/director name keys; not a population-random sample.'
    write_json(output_dir/'summary.json',summary)
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--raw-dir',type=Path,default=Path('D:/datasets/amazon-movie-etl-entity-lineage/raw'))
    parser.add_argument('--output-dir',type=Path,default=Path('reports/real_evidence'))
    args=parser.parse_args()
    print(json.dumps(build(args.raw_dir,args.output_dir),ensure_ascii=False,indent=2))
