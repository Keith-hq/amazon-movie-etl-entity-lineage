"""Conservative entity integration with immutable evidence and field-level lineage.

Input is UTF-8 JSONL. Each row needs source_id, source_kind, url,
snapshot_sha256 (the original snapshot/file SHA-256), acquired_at (ISO-8601),
and product_id. A snapshot file containing several rows needs record_locator.
Single works use title/year/imdb_id/directors/cast/genres; collections use
movies: [{...}, ...]. Persons are {name, external_id?, billing_order?} objects.
Only explicit starring entries become starring. Unknown persons remain distinct
per source credit; IMDb nm identifiers permit automatic person merges.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = Path(__file__).resolve().parents[1] / 'sql' / 'entity_schema.sql'
TRUSTED_IDS = {'imdb', 'imdb_dataset', 'amazon', 'amazon_page',
               'authorized_snapshot', 'manual_verified', 'synthetic_fixture',
               'ucsd_amazon_metadata', 'ucsd_2018', 'offline_snapshot', 'imdb_work_verified'}
AUTHORITY = {'manual_verified': 100, 'imdb': 90, 'imdb_dataset': 90,
             'authorized_snapshot': 75, 'amazon': 70, 'amazon_page': 70,
             'ucsd_amazon_metadata': 60, 'ucsd_2018': 60, 'offline_snapshot': 60, 'synthetic_fixture': 40}
SCALARS = ('title', 'original_title', 'release_year', 'release_date',
           'release_precision', 'release_region', 'release_type', 'date_semantics', 'imdb_id')
MOVIE_FIELDS = SCALARS + ('genres', 'directors', 'cast', 'starring')
MULTI = {'genres', 'directors', 'cast', 'starring', 'movie_ids'}
GENRES = {'action': 'Action', 'adventure': 'Adventure', 'animation': 'Animation',
          'biography': 'Biography', 'comedy': 'Comedy', 'crime': 'Crime',
          'documentary': 'Documentary', 'drama': 'Drama', 'family': 'Family',
          'fantasy': 'Fantasy', 'film noir': 'Film-Noir', 'history': 'History',
          'horror': 'Horror', 'music': 'Music', 'musical': 'Musical',
          'mystery': 'Mystery', 'romance': 'Romance', 'sci fi': 'Sci-Fi',
          'science fiction': 'Sci-Fi', 'short': 'Short', 'sport': 'Sport',
          'thriller': 'Thriller', 'war': 'War', 'western': 'Western'}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def stable(*parts: Any) -> str:
    return hashlib.sha256(canonical(parts).encode('utf-8')).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connection(path):
    db = sqlite3.connect(path)
    db.execute('PRAGMA cache_size=-65536')
    try:
        with db:
            yield db
    finally:
        db.close()


def norm_text(value: Any) -> str:
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).split())


def key_text(value: Any) -> str:
    return re.sub(r'[^\w]+', ' ', norm_text(value).casefold()).strip()


def external(value: Any, prefix: str) -> str | None:
    value = norm_text(value)
    return value if re.fullmatch(prefix + r'\d{5,12}', value) else None


def person_credit(value: Any, position: int) -> dict:
    if isinstance(value, str):
        value = {'name': value}
    if not isinstance(value, dict) or not norm_text(value.get('name')):
        raise ValueError('Person credit requires a nonempty name')
    order = value.get('billing_order', position)
    if isinstance(order, bool) or not isinstance(order, int) or order < 0:
        raise ValueError('billing_order must be a nonnegative integer')
    return {'name': norm_text(value['name']), 'external_id': external(value.get('external_id'), 'nm'),
            'billing_order': order, 'identity_basis': value.get('identity_basis'),
            'dependencies': value.get('dependencies', [])}


def normalized_work(work: dict, trusted: bool = True) -> tuple[dict, list[tuple[str, str]]]:
    """Return canonical values and per-field problems; never invent dates."""
    out: dict = {field: None for field in SCALARS}
    issues = []
    out['title'] = norm_text(work.get('title')) or None
    out['original_title'] = norm_text(work.get('original_title')) or None
    year = work.get('release_year', work.get('year'))
    if year not in (None, ''):
        if not isinstance(year, bool) and re.fullmatch(r'\d{4}', str(year)) and 1800 <= int(year) <= 2200:
            out['release_year'] = int(year)
        else:
            issues.append(('release_year', 'invalid_year'))
    semantics = work.get('date_semantics')
    release = work.get('release_date')
    if release:
        if semantics not in ('theatrical_release', 'festival_release', 'regional_release', 'original_release'):
            issues.append(('release_date', 'release_semantics_unverified'))
        else:
            try:
                release = str(release)
                if re.fullmatch(r'\d{4}', release):
                    precision = 'year'
                    date(int(release), 1, 1)
                elif re.fullmatch(r'\d{4}-\d{2}', release):
                    precision = 'month'
                    date.fromisoformat(release + '-01')
                else:
                    precision = 'day'
                    date.fromisoformat(release)
                if work.get('release_precision', precision) != precision:
                    raise ValueError('precision mismatch')
                if out['release_year'] is not None and int(release[:4]) != out['release_year']:
                    issues.append(('release_date', 'release_year_conflict'))
                else:
                    out.update(release_date=release if precision != 'year' else None, release_year=int(release[:4]),
                               release_precision=precision, date_semantics=semantics)
            except (ValueError, TypeError):
                issues.append(('release_date', 'invalid_date_or_precision'))
    elif out['release_year'] is not None:
        out['release_precision'] = 'year'
    for field in ('release_region', 'release_type'):
        out[field] = norm_text(work.get(field)) or None
    out['imdb_id'] = external(work.get('imdb_id'), 'tt') if trusted else None
    if work.get('imdb_id') and out['imdb_id'] is None:
        issues.append(('imdb_id', 'untrusted_or_invalid_external_id'))
    for field in ('directors', 'cast', 'starring'):
        values = work.get(field, []) or []
        if not isinstance(values, list):
            raise ValueError(f'{field} must be a list')
        out[field] = [person_credit(value, i) for i, value in enumerate(values)]
        if not trusted:
            for credit in out[field]:
                credit['external_id'] = None
    values = work.get('genres', []) or []
    if not isinstance(values, list):
        raise ValueError('genres must be a list')
    out['genres'] = []
    for value in values:
        genre = GENRES.get(key_text(value))
        if genre:
            if genre not in out['genres']:
                out['genres'].append(genre)
        else:
            issues.append(('genres', 'unmapped_genre:' + norm_text(value)))
    return out, issues


def movie_fingerprint(work: dict) -> str | None:
    directors = sorted({p['external_id'] for p in work['directors'] if p['external_id']})
    if work['title'] and work['release_year'] and directors:
        return 'title-year-directors:' + stable(key_text(work['title']), work['release_year'], directors)
    return None


def predict_pair(left: dict, right: dict, entity_type: str = 'movie') -> str:
    """The same conservative rules used by integration; review counts as non-auto."""
    if entity_type == 'person':
        a, b = external(left.get('external_id'), 'nm'), external(right.get('external_id'), 'nm')
        if a and b:
            return 'auto_merge' if a == b else 'do_not_merge'
        return 'review' if key_text(left.get('name')) == key_text(right.get('name')) else 'do_not_merge'
    a, _ = normalized_work(left)
    b, _ = normalized_work(right)
    if a['imdb_id'] and b['imdb_id']:
        return 'auto_merge' if a['imdb_id'] == b['imdb_id'] else 'do_not_merge'
    if movie_fingerprint(a) and movie_fingerprint(a) == movie_fingerprint(b):
        return 'auto_merge'
    if a['release_year'] and b['release_year'] and a['release_year'] != b['release_year']:
        return 'do_not_merge'
    return 'review' if key_text(a['title']) == key_text(b['title']) else 'do_not_merge'


class Integrator:
    def __init__(self, db: sqlite3.Connection, run_id: str, rule_version: str):
        self.db, self.run_id, self.rule_version = db, run_id, rule_version
        self.counts = {'inserted_count': 0, 'updated_count': 0, 'quarantined_count': 0, 'merged_count': 0}
        self.touched: set[tuple[str, str]] = set()

    def issue(self, source: str, kind: str, entity: str, field: str | None, code: str, message: str):
        self.db.execute('INSERT OR IGNORE INTO entity_quality_issue VALUES (?,?,?,?,?,?,?,?,?)',
                        (stable(source, kind, entity, field, code, self.rule_version), source, kind, entity,
                         field, code, message, self.rule_version, self.run_id))

    def assertion(self, kind: str, entity: str, field: str, raw: Any, value: Any, source: str,
                  locator: str, missing: str | None = None, evidence: dict | None = None) -> str:
        evidence = evidence or {}
        ids = []
        for stage in ('extracted', 'normalized'):
            aid = stable(kind, entity, field, source, locator, stage, self.rule_version, raw, value, missing)
            self.db.execute('INSERT OR IGNORE INTO field_assertion VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (aid, kind, entity, field, canonical(raw), canonical(raw if stage == 'extracted' else value),
                             source, locator, stage, 'extract' if stage == 'extracted' else 'normalize',
                             'normalize_v1', self.rule_version, self.run_id, now(),
                             0.0 if value is None else 1.0, 'missing' if value is None else 'observed',
                             missing, canonical(evidence)))
            ids.append(aid)
        self.db.execute('INSERT OR IGNORE INTO assertion_edge VALUES (?,?,?,?,?)',
                        (ids[0], ids[1], 'normalize', 'normalize_v1', self.run_id))
        # Cross-source identity resolution may require an official work↔person
        # relation and a separate name row. Keep those exact TSV inputs as
        # additional parents; they are never attributed to a title.basics row.
        for dependency in evidence.get('dependencies', []):
            if not isinstance(dependency, dict) or not all(dependency.get(k) for k in ('source_url', 'source_file_sha256', 'record_number', 'raw_record_sha256', 'raw_tsv')):
                raise ValueError('Cross-source evidence dependency lacks a stable raw TSV locator')
            encoded = dependency['raw_tsv'].encode('utf-8')
            # Official TSV source hashes normally include their original LF.
            if hashlib.sha256(encoded + b'\n').hexdigest() != dependency['raw_record_sha256'] and hashlib.sha256(encoded + b'\r\n').hexdigest() != dependency['raw_record_sha256'] and hashlib.sha256(encoded).hexdigest() != dependency['raw_record_sha256']:
                raise ValueError('Cross-source dependency raw TSV does not match its source-record SHA-256')
            dep_source = 'src_' + stable('dependency', dependency['source_file_sha256'], dependency['record_number'], dependency['raw_record_sha256'])[:32]
            dep_source_id = 'evidence:' + dependency['source_file_sha256'] + ':' + str(dependency['record_number'])
            payload = canonical(dependency)
            acquired_at = dependency.get('acquired_at') or self.db.execute('SELECT acquired_at FROM source_record WHERE source_record_id=?', (source,)).fetchone()[0]
            self.db.execute('INSERT OR IGNORE INTO source_record VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                            (dep_source, dep_source_id, dependency.get('source_kind','imdb_dataset_evidence'), dependency['source_url'], dependency['raw_record_sha256'],
                             hashlib.sha256(payload.encode()).hexdigest(), acquired_at,
                             f"line:{dependency['record_number']};file_sha256:{dependency['source_file_sha256']}", payload, 1, self.run_id))
            dep_aid = stable(kind, entity, field, dep_source, 'evidence_input', self.rule_version)
            self.db.execute('INSERT OR IGNORE INTO field_assertion VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (dep_aid, kind, entity, field, canonical(dependency['raw_tsv']), canonical(dependency['raw_tsv']),
                             dep_source, 'official_tsv_row', 'extracted', 'evidence_input', 'cross_source_identity_v1', self.rule_version,
                             self.run_id, now(), 1.0, 'observed', None, canonical({'source_file_sha256': dependency['source_file_sha256']})))
            self.db.execute('INSERT OR IGNORE INTO assertion_edge VALUES (?,?,?,?,?)',
                            (dep_aid, ids[1], 'cross_source_identity_resolution', 'cross_source_identity_v1', self.run_id))
        self.touched.add((kind, entity))
        return ids[1]

    def decision(self, kind: str, source: str, source_key: str, target: str, candidate: str | None,
                 decision: str, confidence: float, reason: str, evidence: dict):
        did = stable(kind, source, source_key, target, candidate, decision, self.rule_version)
        inserted = self.db.execute('INSERT OR IGNORE INTO merge_decision VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                  (did, kind, source, source_key, target, candidate, decision, confidence,
                                   0.98, canonical(evidence), reason, self.rule_version, self.run_id)).rowcount
        if inserted and decision == 'auto_merge':
            self.counts['merged_count'] += 1

    def movie(self, source: str, raw: dict, product: str, index: int, classification: str, trusted: bool):
        work, problems = normalized_work(raw, trusted)
        fingerprint = movie_fingerprint(work)
        identity = 'imdb:' + work['imdb_id'] if work['imdb_id'] else fingerprint
        source_key = f'{product}:movies[{index}]'
        candidate = None
        reason = 'Insufficient identity evidence; isolated provisional entity'
        decision = 'review'
        if identity:
            rows = self.db.execute('SELECT DISTINCT m.* FROM movie_identity_evidence i JOIN movie m USING(movie_id) JOIN source_record s USING(source_record_id) WHERE identity_key=? AND s.is_current=1',
                                   (identity,)).fetchall()
            if not rows and fingerprint:
                rows = self.db.execute('SELECT DISTINCT m.* FROM movie_identity_evidence i JOIN movie m USING(movie_id) JOIN source_record s USING(source_record_id) WHERE identity_key=? AND s.is_current=1',
                                       (fingerprint,)).fetchall()
                if work['imdb_id']:
                    # Compare immutable identity keys too: canonical ID can be NULL
                    # after conflicts or source withdrawal and must not erase a guard.
                    rows = [m for m in rows if not self.db.execute(
                        "SELECT 1 FROM movie_identity WHERE movie_id=? AND identity_key LIKE 'imdb:%' AND identity_key<>?",
                        (m['movie_id'], 'imdb:' + work['imdb_id'])).fetchone()]
            if len(rows) == 1:
                candidate = rows[0]['movie_id']
            elif len(rows) > 1:
                identity = None  # Ambiguous cluster cannot be joined by transitive evidence.
        movie_id = candidate or 'mov_' + stable(identity or ('provisional', product, index, key_text(work['title'])))[:24]
        if candidate:
            decision, reason = 'auto_merge', 'Exact trusted IMDb ID or exact title + year + external director ID'
        elif identity:
            decision, reason = 'new_entity', 'New corroborated identity; no existing compatible work'
        inserted = self.db.execute('INSERT OR IGNORE INTO movie(movie_id,title,release_year,imdb_id) VALUES (?,?,?,?)',
                                  (movie_id, work['title'], work['release_year'], work['imdb_id'])).rowcount
        self.counts['inserted_count'] += inserted
        for key in (identity, fingerprint):
            if key:
                self.db.execute('INSERT OR IGNORE INTO movie_identity VALUES (?,?)', (key, movie_id))
                self.db.execute('INSERT OR IGNORE INTO movie_identity_evidence VALUES (?,?,?,?)', (key, movie_id, source, self.rule_version))
        # Explicitly record hard non-merges and title-only review candidates.
        if work['title']:
            for other in self.db.execute('SELECT m.movie_id,m.title,m.release_year,m.imdb_id FROM movie_title_index i JOIN movie m USING(movie_id) WHERE i.title_key=? AND m.movie_id<>?', (key_text(work['title']), movie_id)):
                if key_text(other['title']) != key_text(work['title']):
                    continue
                conflict = bool(work['imdb_id'] and other['imdb_id'] and work['imdb_id'] != other['imdb_id']) or bool(
                    work['release_year'] and other['release_year'] and work['release_year'] != other['release_year'])
                self.decision('movie', source, source_key, movie_id, other['movie_id'],
                              'do_not_merge' if conflict else 'review', 1.0 if conflict else 0.5,
                              'Conflicting work identifiers/year' if conflict else 'Title alone is insufficient',
                              {'incoming_imdb_id': work['imdb_id'], 'incoming_year': work['release_year'], 'candidate': dict(other)})
            self.db.execute('INSERT OR IGNORE INTO movie_title_index VALUES (?,?)', (key_text(work['title']), movie_id))
        self.decision('movie', source, source_key, movie_id, candidate, decision, 1.0 if identity else 0.5,
                      reason, {'imdb_id': work['imdb_id'], 'fingerprint': fingerprint,
                               'normalized_title': key_text(work['title']), 'release_year': work['release_year']})
        self.db.execute('INSERT OR IGNORE INTO product_movie VALUES (?,?,?,?,?,?,?)',
                        (product, movie_id, source, 'contains' if classification == 'collection' else 'edition_of',
                         'confirmed' if identity else 'review', canonical({'identity': identity, 'reason': reason}), self.rule_version))
        self.assertion('product', product, 'movie_ids', raw, movie_id, source, f'movies[{index}]#identity',
                       evidence={'match_status': 'confirmed' if identity else 'review', 'reason': reason,
                                 'relation_type': 'contains' if classification == 'collection' else 'edition_of'})
        issue_map = dict(problems)
        release_assertion = None
        for field in SCALARS:
            raw_value = raw.get(field, raw.get('year') if field == 'release_year' else None)
            locator = f'movies[{index}].{field}'
            if field == 'release_year' and raw_value is None and raw.get('release_date'):
                raw_value, locator = raw['release_date'], f'movies[{index}].release_date#year_projection'
            if field == 'release_precision' and raw_value is None:
                raw_value = raw.get('release_date') or raw.get('release_year', raw.get('year'))
                locator = f'movies[{index}].release_date_or_year#precision'
            missing_reason = issue_map.get(field, 'source_missing') if work[field] is None else None
            if field == 'release_date' and re.fullmatch(r'\d{4}', str(raw.get('release_date', ''))) and work['release_year']:
                missing_reason = 'only_year_known'
            aid = self.assertion('movie', movie_id, field, raw_value, work[field], source, locator,
                                 missing_reason,
                                 {'identity_rule': reason, 'date_semantics': work['date_semantics'],
                                  'field_evidence': raw.get('field_evidence', {}).get(field)})
            if field == 'release_date':
                release_assertion = aid
        if work['release_date']:
            self.db.execute('INSERT OR IGNORE INTO movie_release VALUES (?,?,?,?,?,?,?,?,?)',
                            (movie_id, work['release_date'], work['release_precision'], work['release_region'],
                             work['release_type'], work['date_semantics'], source, release_assertion, self.rule_version))
        for field, code in problems:
            self.issue(source, 'movie', movie_id, field, code, 'Candidate retained in raw source; invalid/unverified canonical value excluded')
        for genre in work['genres']:
            self.assertion('movie', movie_id, 'genres', raw.get('genres'), genre, source, f'movies[{index}].genres.{genre}')
        if not work['genres']:
            self.assertion('movie', movie_id, 'genres', raw.get('genres'), None, source, f'movies[{index}].genres', 'source_missing_or_unmapped')
        for field, role in (('directors', 'director'), ('cast', 'cast'), ('starring', 'starring')):
            for position, credit in enumerate(work[field]):
                person_id = self.person(source, movie_id, credit, role, f'movies[{index}].{field}[{position}]', trusted)
                self.assertion('movie', movie_id, field, raw.get(field, [])[position], person_id, source,
                               f'movies[{index}].{field}[{position}]', evidence={'role': role, 'billing_order': credit['billing_order'],
                                   'identity_basis': raw.get(field, [])[position].get('identity_basis') if isinstance(raw.get(field, [])[position], dict) else None,
                                   'dependencies': credit.get('dependencies', [])})
            if not work[field]:
                self.assertion('movie', movie_id, field, raw.get(field), None, source, f'movies[{index}].{field}', 'source_missing')

    def person(self, source: str, movie: str, credit: dict, role: str, locator: str, trusted: bool) -> str:
        ext = credit['external_id'] if trusted else None
        # No name-only merging, including names repeated across unrelated movies.
        person_id = 'per_' + stable('imdb', ext)[:24] if ext else 'per_' + stable('unresolved', source, movie, locator)[:24]
        exists = self.db.execute('SELECT 1 FROM person WHERE person_id=?', (person_id,)).fetchone()
        self.counts['inserted_count'] += self.db.execute('INSERT OR IGNORE INTO person(person_id,external_id) VALUES (?,?)', (person_id, ext)).rowcount
        self.db.execute('INSERT OR IGNORE INTO person_alias VALUES (?,?,?,?)', (person_id, credit['name'], source, self.rule_version))
        self.db.execute('INSERT OR IGNORE INTO movie_person VALUES (?,?,?,?,?,?)',
                        (movie, person_id, role, credit['billing_order'], source, self.rule_version))
        self.assertion('person', person_id, 'canonical_name', credit['name'], credit['name'], source, locator + '.name',
                       evidence={'dependencies': credit.get('dependencies', [])})
        self.assertion('person', person_id, 'external_id', credit['external_id'], ext, source, locator + '.external_id',
                       'source_missing_or_untrusted' if ext is None else None,
                       evidence={'identity_basis': credit.get('identity_basis'), 'dependencies': credit.get('dependencies', [])})
        self.decision('person', source, locator, person_id, person_id if exists else None,
                      'auto_merge' if exists and ext else ('new_entity' if ext else 'review'), 1.0 if ext else 0.5,
                      'Exact IMDb person identifier' if ext else 'Name alone cannot resolve identity', {'external_id': ext, 'name': credit['name'], 'role': role})
        return person_id

    def row(self, raw: dict, line: int):
        for field in ('source_id', 'source_kind', 'url', 'snapshot_sha256', 'acquired_at', 'product_id'):
            if not isinstance(raw.get(field), str) or not raw[field].strip():
                raise ValueError(f'Line {line}: missing string metadata {field}')
        if not re.fullmatch(r'[a-fA-F0-9]{64}', raw['snapshot_sha256']):
            raise ValueError(f'Line {line}: invalid snapshot SHA-256')
        if raw.get('snapshot_path'):
            snapshot_path = Path(raw['snapshot_path'])
            if not snapshot_path.is_file():
                raise ValueError(f'Line {line}: declared evidence snapshot is missing: {snapshot_path}')
            if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != raw['snapshot_sha256'].lower():
                raise ValueError(f'Line {line}: evidence snapshot SHA-256 mismatch: {snapshot_path}')
        acquired = datetime.fromisoformat(raw['acquired_at'].replace('Z', '+00:00'))
        if acquired.tzinfo is None:
            raise ValueError(f'Line {line}: acquired_at requires an explicit timezone')
        payload_hash = hashlib.sha256(canonical(raw).encode()).hexdigest()
        source = 'src_' + stable(raw['source_id'], raw['snapshot_sha256'].lower(), payload_hash)[:32]
        for row in self.db.execute('SELECT DISTINCT a.entity_type,a.entity_id FROM field_assertion a JOIN source_record s USING(source_record_id) WHERE s.source_id=?', (raw['source_id'],)):
            self.touched.add((row[0], row[1]))
        self.db.execute('UPDATE source_record SET is_current=0 WHERE source_id=? AND source_record_id<>?', (raw['source_id'], source))
        self.db.execute('INSERT OR IGNORE INTO source_record VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                        (source, raw['source_id'], raw['source_kind'], raw['url'], raw['snapshot_sha256'].lower(),
                         payload_hash, raw['acquired_at'], str(raw.get('record_locator', f'jsonl:{line}')),
                         canonical(raw), 1, self.run_id))
        self.db.execute('UPDATE source_record SET is_current=1 WHERE source_record_id=?', (source,))
        if self.db.execute('SELECT 1 FROM source_integration WHERE source_record_id=? AND rule_version=?', (source, self.rule_version)).fetchone():
            return
        product = raw['product_id']
        if not self.db.execute('SELECT 1 FROM product WHERE product_id=?', (product,)).fetchone():
            raise ValueError(f'Line {line}: product {product} absent from raw product inventory')
        classification = raw.get('classification', 'pending')
        if classification == 'pending':
            classification = 'uncertain'
        if classification not in ('movie', 'non_movie', 'collection', 'series', 'concert_other', 'uncertain'):
            raise ValueError(f'Line {line}: invalid classification {classification!r}')
        metadata = raw.get('metadata_json', {})
        if not isinstance(metadata, dict):
            raise ValueError(f'Line {line}: metadata_json must be an object')
        product_title = raw.get('title') or metadata.get('title')
        self.assertion('product', product, 'title', product_title, norm_text(product_title) or None, source, 'title',
                       'source_missing' if not norm_text(product_title) else None)
        self.assertion('product', product, 'classification', classification, classification, source, 'classification',
                       evidence={'classification_evidence': raw.get('classification_evidence') or metadata.get('classification_evidence')})
        edition = raw.get('edition') or metadata.get('edition') or {}
        if not isinstance(edition, dict):
            raise ValueError(f'Line {line}: edition must be an object')
        for field, value in edition.items():
            self.assertion('product', product, 'edition.' + field, value, value, source, 'edition.' + field)
        self.db.execute('INSERT OR IGNORE INTO source_integration VALUES (?,?)', (source, self.rule_version))
        if classification not in ('movie', 'collection'):
            self.issue(source, 'product', product, 'classification', 'not_a_confirmed_movie',
                       f'No movie mapping for classification={classification!r}; original reviews remain on the product')
            return
        works_input = raw.get('movies', metadata.get('movies'))
        if classification == 'collection' and not works_input:
            self.issue(source, 'product', product, 'movies', 'collection_contents_unverified',
                       'Collection contents are not evidenced; no work mapping is invented')
            return
        works = works_input if works_input is not None else [raw]
        if not isinstance(works, list) or not works:
            raise ValueError(f'Line {line}: movies must be a nonempty list')
        if len(works) > 1 and classification != 'collection':
            raise ValueError(f'Line {line}: multiple works require classification=collection')
        for index, work in enumerate(works):
            self.movie(source, work, product, index, classification, raw['source_kind'] in TRUSTED_IDS)

    def select(self, kind: str, entity: str):
        fields = [row[0] for row in self.db.execute('SELECT DISTINCT field_name FROM field_assertion WHERE entity_type=? AND entity_id=?', (kind, entity))]
        # Date attributes must come from the chosen date evidence, in this order.
        fields.sort(key=lambda f: ({'release_year': 0, 'release_date': 1, 'release_precision': 2,
                                   'release_region': 3, 'release_type': 4, 'date_semantics': 5}.get(f, 10), f))
        for field in fields:
            candidates = self.db.execute('SELECT a.*,s.source_kind,s.acquired_at FROM field_assertion a JOIN source_record s USING(source_record_id) WHERE a.entity_type=? AND a.entity_id=? AND a.field_name=? AND a.stage=\'normalized\' AND s.is_current=1', (kind, entity, field)).fetchall()
            # Current rule supersedes old normalized candidates from the same source locator.
            # A partial rule upgrade supersedes only sources actually replayed
            # under this rule. Unchanged independent source evidence stays live.
            replayed_sources = {r['source_record_id'] for r in candidates if r['rule_version'] == self.rule_version}
            candidates = [r for r in candidates if r['source_record_id'] not in replayed_sources or r['rule_version'] == self.rule_version]
            ids = sorted(r['assertion_id'] for r in candidates)
            observed = [r for r in candidates if json.loads(r['normalized_value']) is not None]
            if kind == 'movie' and field == 'release_date':
                year = self.db.execute('SELECT release_year FROM movie WHERE movie_id=?', (entity,)).fetchone()[0]
                if year is not None:
                    observed = [r for r in observed if int(json.loads(r['normalized_value'])[:4]) == year]
                else:
                    observed = []
            if kind == 'movie' and field in ('release_precision', 'release_region', 'release_type', 'date_semantics'):
                chosen_date = self.db.execute('SELECT a.source_record_id FROM field_selection s JOIN field_assertion a ON a.assertion_id=s.selected_assertion_id WHERE s.entity_type=\'movie\' AND s.entity_id=? AND s.field_name=\'release_date\' AND s.is_current=1', (entity,)).fetchone()
                if chosen_date:
                    observed = [r for r in observed if r['source_record_id'] == chosen_date[0]]
                elif field == 'release_precision':
                    observed = [r for r in observed if json.loads(r['normalized_value']) == 'year']
                else:
                    observed = []
            groups: dict[str, list] = {}
            for row in observed:
                groups.setdefault(row['normalized_value'], []).append(row)
            selected = []
            decision = 'missing'
            reason = 'No current verified source value; see per-candidate missing_reason'
            if kind == 'movie' and field == 'release_date' and not observed and any(json.loads(r['normalized_value']) is not None for r in candidates):
                decision, reason = 'conflict', 'Date year conflicts with selected release year; preserve date candidates without a canonical date'
            if groups:
                if field in MULTI:
                    selected = [min(rows, key=lambda r: (-AUTHORITY.get(r['source_kind'], 20), r['assertion_id'])) for _, rows in sorted(groups.items())]
                    decision, reason = 'union', 'Each member has its own source assertion; roles remain distinct'
                else:
                    def score(row):
                        # Values already passed semantic/identity validation. A
                        # more precise verified date wins only at equal authority.
                        precision = len(str(json.loads(row['normalized_value']))) if field == 'release_date' else 0
                        return (AUTHORITY.get(row['source_kind'], 20), precision)
                    scored = [(max(score(r) for r in rows), value, rows) for value, rows in groups.items()]
                    top = max(score for score, _, _ in scored)
                    winners = [(value, rows) for score, value, rows in scored if score == top]
                    if len(winners) == 1:
                        selected = [min(winners[0][1], key=lambda r: r['assertion_id'])]
                        decision = 'selected'
                        reason = f'Highest validated score(authority,date_precision_length)={top}; acquired_at is retained for audit, not a semantic tie-breaker; majority and ingestion order do not decide'
                    else:
                        decision, reason = 'conflict', f'{len(winners)} distinct values tie at validated score(authority,date_precision_length)={top}; canonical field remains NULL'
                        self.issue(None, kind, entity, field, 'unresolved_conflict', reason)
            old = {(r['normalized_value'], r['decision'], r['selected_assertion_id']) for r in self.db.execute('SELECT * FROM field_selection WHERE entity_type=? AND entity_id=? AND field_name=? AND is_current=1', (kind, entity, field))}
            self.db.execute('UPDATE field_selection SET is_current=0 WHERE entity_type=? AND entity_id=? AND field_name=?', (kind, entity, field))
            current_values = []
            for row in selected or [None]:
                value, aid = (row['normalized_value'], row['assertion_id']) if row else ('null', None)
                sid = stable(kind, entity, field, ids, value, aid, decision, self.rule_version)
                self.db.execute('INSERT OR IGNORE INTO field_selection VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                (sid, kind, entity, field, aid, value, canonical(ids), decision, reason,
                                 self.rule_version, self.run_id, now(), 1))
                self.db.execute('UPDATE field_selection SET is_current=1 WHERE selection_id=?', (sid,))
                current_values.append((value, decision, aid))
            if old and old != set(current_values):
                self.counts['updated_count'] += 1
            value = json.loads(selected[0]['normalized_value']) if len(selected) == 1 else None
            if kind == 'movie' and field in SCALARS:
                self.db.execute(f'UPDATE movie SET {field}=? WHERE movie_id=?', (value, entity))
            elif kind == 'person' and field in ('canonical_name', 'external_id'):
                self.db.execute(f'UPDATE person SET {field}=? WHERE person_id=?', (value, entity))
            elif kind == 'movie' and field == 'genres':
                self.db.execute('DELETE FROM movie_genre WHERE movie_id=?', (entity,))
                for row in selected:
                    self.db.execute('INSERT INTO movie_genre VALUES (?,?,?)', (entity, json.loads(row['normalized_value']), row['assertion_id']))
            elif kind == 'product' and field.startswith('edition.'):
                if not hasattr(self, '_edition_values'):
                    self._edition_values = {}
                self._edition_values.setdefault(entity, {})[field[len('edition.'):]] = value
                columns = {r[1] for r in self.db.execute('PRAGMA table_info(product_edition)')}
                if 'product_edition' in {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")} and {'product_id','metadata_json'}.issubset(columns):
                    all_values = self._edition_values[entity]
                    self.db.execute('INSERT INTO product_edition(product_id,metadata_json,updated_at) VALUES (?,?,?) ON CONFLICT(product_id) DO UPDATE SET metadata_json=excluded.metadata_json,updated_at=excluded.updated_at',
                                    (entity, canonical(all_values), now()))
            elif kind == 'product' and field == 'classification':
                columns = {r[1] for r in self.db.execute('PRAGMA table_info(product)')}
                if 'classification' in columns:
                    self.db.execute('UPDATE product SET classification=? WHERE product_id=?', (value or 'uncertain', entity))
                if value is None:
                    self.issue(None, 'product', entity, field, 'classification_unresolved',
                               'Conflicting or missing current classification; canonical product classification is uncertain')
        if kind in ('movie', 'person'):
            conflicting = self.db.execute('SELECT 1 FROM field_selection WHERE entity_type=? AND entity_id=? AND is_current=1 AND decision=\'conflict\' LIMIT 1', (kind, entity)).fetchone()
            active = self.db.execute('SELECT 1 FROM field_assertion a JOIN source_record s USING(source_record_id) WHERE a.entity_type=? AND a.entity_id=? AND s.is_current=1 LIMIT 1', (kind, entity)).fetchone()
            self.db.execute(f'UPDATE {kind} SET quality_status=? WHERE {kind}_id=?', ('conflict' if conflicting else ('observed' if active else 'superseded'), entity))


def integrate(db_path: str | Path, input_path: str | Path, rule_version: str = '1.0.0') -> dict:
    """Atomically integrate a JSONL batch. Any invalid input rolls the batch back.

    Replaying identical input/rules adds only an entity_run audit row; canonical
    entities, assertions, relationships and decisions remain idempotent.
    """
    from .ingest import ingest_lock
    with ingest_lock(db_path):
        return _integrate(db_path, input_path, rule_version)


def _integrate(db_path, input_path, rule_version):
    if not re.fullmatch(r'\d+\.\d+\.\d+', rule_version):
        raise ValueError('rule_version must be a three-part numeric version')
    input_path = Path(input_path)
    with input_path.open('rb') as source_stream:
        digest = hashlib.file_digest(source_stream, 'sha256').hexdigest()
    db = sqlite3.connect(db_path, timeout=120)
    db.execute('PRAGMA cache_size=-65536')
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA.read_text(encoding='utf-8'))
    # A process can terminate after creating an entity_run but before its
    # completion update. Mark that abandoned attempt before retrying the same
    # immutable input so run history remains truthful and recoverable.
    with db:
        db.execute(
            """UPDATE entity_run
               SET status='interrupted', finished_at=?
             WHERE status='running' AND rule_version=?
               AND input_path=? AND input_sha256=?""",
            (now(), rule_version, str(input_path.resolve()), digest),
        )
    run_id = 'entity_' + uuid.uuid4().hex
    db.execute('INSERT INTO entity_run(run_id,rule_version,input_path,input_sha256,started_at,status) VALUES (?,?,?,?,?,?)',
               (run_id, rule_version, str(input_path.resolve()), digest, now(), 'running'))
    db.commit()
    integrator = Integrator(db, run_id, rule_version)
    try:
        with db:
            with input_path.open(encoding='utf-8-sig') as stream:
                for line, text in enumerate(stream, 1):
                    if text.strip():
                        raw = json.loads(text)
                        if not isinstance(raw, dict):
                            raise ValueError(f'Line {line}: record must be an object')
                        integrator.row(raw, line)
            for kind, entity in sorted(integrator.touched):
                integrator.select(kind, entity)
            # The schema enables foreign_keys before this transaction, so every
            # changed relationship is checked by SQLite on write. Scanning the
            # entire raw-review warehouse for every metadata batch caused hours
            # of repeated I/O. Full checks remain in quality/audit before release.
            counts = integrator.counts
            db.execute('UPDATE entity_run SET status=\'completed\',finished_at=?,inserted_count=?,updated_count=?,quarantined_count=?,merged_count=? WHERE run_id=?',
                       (now(), counts['inserted_count'], counts['updated_count'], counts['quarantined_count'], counts['merged_count'], run_id))
        return {'run_id': run_id, 'status': 'completed', 'input_sha256': digest, **integrator.counts}
    except Exception:
        db.rollback()
        db.execute('UPDATE entity_run SET status=\'failed\',finished_at=? WHERE run_id=?', (now(), run_id))
        db.commit()
        raise
    finally:
        db.close()


def query_lineage(db_path: str | Path, entity_type: str, entity_id: str, field_name: str) -> dict:
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        selections = [dict(r) for r in db.execute('SELECT * FROM field_selection WHERE entity_type=? AND entity_id=? AND field_name=? AND is_current=1', (entity_type, entity_id, field_name))]
        chosen = {r['selected_assertion_id'] for r in selections if r['selected_assertion_id']}
        candidates = []
        for row in db.execute('SELECT a.*,s.source_id,s.source_kind,s.url,s.snapshot_sha256,s.payload_sha256,s.acquired_at,s.record_locator,s.is_current AS source_current FROM field_assertion a JOIN source_record s USING(source_record_id) WHERE a.entity_type=? AND a.entity_id=? AND a.field_name=? ORDER BY a.created_at,a.assertion_id', (entity_type, entity_id, field_name)):
            item = dict(row)
            item['adopted'] = item['assertion_id'] in chosen
            item['parents'] = [r[0] for r in db.execute('SELECT parent_assertion_id FROM assertion_edge WHERE child_assertion_id=?', (item['assertion_id'],))]
            candidates.append(item)
        return {'entity_type': entity_type, 'entity_id': entity_id, 'field_name': field_name,
                'final_values': [json.loads(s['normalized_value']) for s in selections if s['selected_assertion_id']],
                'selections': selections, 'candidates': candidates}


def impact(db_path: str | Path, source_record_id: str) -> list[dict]:
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute('''
          WITH RECURSIVE affected(assertion_id) AS (
            SELECT assertion_id FROM field_assertion WHERE source_record_id=?
            UNION SELECT e.child_assertion_id FROM assertion_edge e JOIN affected a ON e.parent_assertion_id=a.assertion_id
          ) SELECT DISTINCT a.entity_type,a.entity_id,a.field_name,
             CASE WHEN EXISTS (SELECT 1 FROM field_selection f WHERE f.selected_assertion_id=a.assertion_id AND f.is_current=1) THEN 1 ELSE 0 END AS currently_selected
          FROM field_assertion a JOIN affected x USING(assertion_id)
          ORDER BY a.entity_type,a.entity_id,a.field_name,currently_selected DESC
        ''', (source_record_id,))]


def product_lineage(db_path: str | Path, product_id: str) -> dict:
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute('SELECT pm.*,s.is_current,s.source_kind,s.url FROM product_movie pm JOIN source_record s USING(source_record_id) WHERE pm.product_id=?', (product_id,))]
        return {'product_id': product_id, 'mappings': rows, 'comment_policy': 'Reviews remain on the product; collections never duplicate reviews across works.'}


def person_lineage(db_path: str | Path, person_id: str) -> dict:
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        return {'person_id': person_id,
                'aliases': [dict(r) for r in db.execute('SELECT pa.*,s.url,s.snapshot_sha256,s.is_current FROM person_alias pa JOIN source_record s USING(source_record_id) WHERE person_id=?', (person_id,))],
                'credits': [dict(r) for r in db.execute('SELECT mp.*,s.is_current FROM movie_person mp JOIN source_record s USING(source_record_id) WHERE person_id=?', (person_id,))],
                'decisions': [dict(r) for r in db.execute('SELECT * FROM merge_decision WHERE entity_type=\'person\' AND target_entity_id=?', (person_id,))]}


def evaluate_pairs(input_path: str | Path, entity_type: str = 'movie', minimum_pairs: int = 100) -> dict:
    """Validate explicit human reviews, then report sample auto-merge P/R/F1.

    Rows require pair_id, split='evaluation', annotation_origin='human',
    annotator, annotated_at, evidence, label:boolean, left/right:object,
    annotation_method='manual_evidence_review', human_review_confirmed=true.
    Synthetic fixtures or unlabelled templates cannot produce acceptance metrics.
    """
    if entity_type not in ('movie', 'person'):
        raise ValueError('entity_type must be movie or person')
    if minimum_pairs < 100:
        raise ValueError('Acceptance evaluation requires at least 100 pairs')
    pairs = []
    seen = set()
    pending = 0
    excluded_examples = 0
    with Path(input_path).open(encoding='utf-8-sig') as stream:
        for line, text in enumerate(stream, 1):
            if not text.strip():
                continue
            row = json.loads(text)
            if row.get('evaluation_role') == 'development_example':
                excluded_examples += 1
                continue
            if row.get('label') is None and row.get('annotation_origin') == 'unlabelled':
                pending += 1
                continue
            if row.get('split') != 'evaluation' or row.get('annotation_origin') != 'human':
                raise ValueError(f'Line {line}: only independent human evaluation labels are accepted')
            if row.get('annotation_method') != 'manual_evidence_review' or row.get('human_review_confirmed') is not True:
                raise ValueError(f'Line {line}: explicit human review confirmation is required; programmatic suggestions are not human labels')
            for field in ('pair_id', 'annotator', 'annotated_at', 'evidence'):
                if not row.get(field):
                    raise ValueError(f'Line {line}: missing {field}')
            if not isinstance(row.get('label'), bool) or not isinstance(row.get('left'), dict) or not isinstance(row.get('right'), dict):
                raise ValueError(f'Line {line}: label must be boolean; left/right must be objects')
            if row.get('synthetic') or any(v.get('source_kind') == 'synthetic_fixture' for v in (row['left'], row['right'])):
                raise ValueError('Synthetic test data cannot be used as human acceptance evidence')
            identity = stable(sorted([canonical(row['left']), canonical(row['right'])]))
            if row['pair_id'] in seen or identity in seen:
                raise ValueError('Duplicate evaluation pair')
            seen.update((row['pair_id'], identity))
            stamp = datetime.fromisoformat(str(row['annotated_at']).replace('Z', '+00:00'))
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError(f'Line {line}: annotated_at requires a timezone')
            pairs.append(row)
    if len(pairs) < minimum_pairs or len({p['label'] for p in pairs}) < 2:
        raise ValueError(f'Require at least {minimum_pairs} independently labelled pairs including both positive and negative cases')
    tp = fp = fn = tn = review = 0
    errors = []
    for row in pairs:
        decision = predict_pair(row['left'], row['right'], entity_type)
        predicted = decision == 'auto_merge'
        actual = row['label']
        review += decision == 'review'
        tp += predicted and actual
        fp += predicted and not actual
        fn += not predicted and actual
        tn += not predicted and not actual
        if predicted != actual:
            errors.append({'pair_id': row['pair_id'], 'predicted': decision, 'label': actual})
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else (0.0 if precision == 0 or recall == 0 else None)
    ai_assisted = sum(bool(row.get('ai_review')) or row.get('review_workflow') == 'ai_assisted_human_review' for row in pairs)
    return {'entity_type': entity_type, 'pairs': len(pairs), 'pending_pairs': pending,
            'excluded_development_examples': excluded_examples, 'ai_assisted_human_reviewed_pairs': ai_assisted,
            'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'precision': precision, 'recall': recall, 'f1': f1, 'review_rate': review / len(pairs),
            'zero_denominator_policy': 'undefined metrics are null', 'errors': errors,
            'scope': ('Human-reviewed sample only; AI suggestions were visible for the reported AI-assisted pairs. '
                      'Not a blind independent assessment; does not establish population accuracy, held-out status or human provenance automatically.')}


def audit_entities(db_path: str | Path, allow_synthetic: bool = False) -> dict:
    """Independently verify canonical values against immutable current evidence.

    This audit inspects stored facts rather than rerunning matching rules.
    ``allow_synthetic`` is reserved for the isolated regression/demo database.
    """
    errors = []
    counts = {}
    checks = {'foreign_keys': True, 'selection_evidence': True, 'canonical_fields': True,
              'member_evidence': True, 'date_consistency': True, 'production_sources': True}
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.execute('PRAGMA cache_size=-2097152')
        db.execute('BEGIN')
        required = {'movie', 'person', 'field_assertion', 'field_selection', 'source_record'}
        if not required.issubset(present):
            return {'passed': False, 'checks': {}, 'counts': {}, 'errors': ['Entity schema missing: ' + ','.join(sorted(required - present))]}
        for table in ('movie', 'person', 'product_movie', 'movie_person', 'product_edition', 'field_assertion', 'field_selection', 'source_record'):
            counts[table] = db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        foreign = [tuple(r) for r in db.execute('PRAGMA foreign_key_check')]
        if foreign:
            checks['foreign_keys'] = False
            errors.append({'foreign_key_violations': foreign[:50]})
        counts['synthetic_source_records'] = db.execute("SELECT COUNT(*) FROM source_record WHERE source_kind='synthetic_fixture'").fetchone()[0]
        if counts['synthetic_source_records'] and not allow_synthetic:
            checks['production_sources'] = False
            errors.append('Synthetic fixtures are present in a production audit')
        for selection in db.execute('SELECT * FROM field_selection WHERE is_current=1'):
            aid = selection['selected_assertion_id']
            if not aid:
                if selection['normalized_value'] != 'null' or selection['decision'] not in ('missing', 'conflict'):
                    checks['selection_evidence'] = False
                    errors.append({'invalid_null_selection': selection['selection_id']})
                continue
            assertion = db.execute('SELECT a.*,s.is_current FROM field_assertion a JOIN source_record s USING(source_record_id) WHERE assertion_id=?', (aid,)).fetchone()
            valid = assertion and all(assertion[field] == selection[field] for field in ('entity_type', 'entity_id', 'field_name', 'normalized_value'))
            valid = valid and assertion['stage'] == 'normalized' and assertion['is_current'] == 1
            valid = valid and aid in json.loads(selection['candidate_assertion_ids'])
            valid = valid and bool(db.execute('SELECT 1 FROM assertion_edge e JOIN field_assertion p ON p.assertion_id=e.parent_assertion_id WHERE e.child_assertion_id=? AND p.source_record_id=? AND p.entity_type=? AND p.entity_id=? AND p.field_name=? AND p.stage=\'extracted\'',
                                             (aid, assertion['source_record_id'], assertion['entity_type'], assertion['entity_id'], assertion['field_name'])).fetchone())
            if not valid:
                checks['selection_evidence'] = False
                errors.append({'invalid_selection_evidence': selection['selection_id']})
            if selection['entity_type'] == 'product' and selection['field_name'] == 'movie_ids':
                movie_id = json.loads(selection['normalized_value'])
                if not db.execute('SELECT 1 FROM product_movie pm JOIN source_record s USING(source_record_id) WHERE pm.product_id=? AND pm.movie_id=? AND pm.source_record_id=? AND pm.rule_version=? AND s.is_current=1',
                                  (selection['entity_id'], movie_id, assertion['source_record_id'], selection['rule_version'])).fetchone():
                    checks['member_evidence'] = False
                    errors.append({'current_movie_identity_selection_without_mapping': selection['selection_id']})
        for kind, fields in (('movie', SCALARS), ('person', ('canonical_name', 'external_id'))):
            for entity in db.execute(f'SELECT * FROM {kind}'):
                for field in fields:
                    if entity[field] is None:
                        continue
                    evidence = db.execute('SELECT 1 FROM field_selection fs JOIN field_assertion a ON a.assertion_id=fs.selected_assertion_id JOIN source_record s USING(source_record_id) WHERE fs.entity_type=? AND fs.entity_id=? AND fs.field_name=? AND fs.is_current=1 AND s.is_current=1 AND fs.normalized_value=? AND a.normalized_value=fs.normalized_value',
                                          (kind, entity[kind + '_id'], field, canonical(entity[field]))).fetchone()
                    if not evidence:
                        checks['canonical_fields'] = False
                        errors.append({'canonical_field_without_evidence': [kind, entity[kind + '_id'], field]})
                if kind == 'movie' and entity['release_date']:
                    value = entity['release_date']
                    expected = {4: 'year', 7: 'month', 10: 'day'}.get(len(value))
                    if expected == 'year' or expected != entity['release_precision'] or entity['release_year'] != int(value[:4]) or entity['date_semantics'] not in ('theatrical_release', 'festival_release', 'regional_release', 'original_release'):
                        checks['date_consistency'] = False
                        errors.append({'date_inconsistency': entity['movie_id']})
        if 'classification' in {r[1] for r in db.execute('PRAGMA table_info(product)')}:
            for selected in db.execute("SELECT fs.entity_id,fs.normalized_value,p.classification FROM field_selection fs JOIN product p ON p.product_id=fs.entity_id WHERE fs.entity_type='product' AND fs.field_name='classification' AND fs.is_current=1"):
                expected = json.loads(selected['normalized_value']) or 'uncertain'
                if selected['classification'] != expected:
                    checks['canonical_fields'] = False
                    errors.append({'product_classification_mismatch': selected['entity_id']})
        if {'product_id','metadata_json'}.issubset({r[1] for r in db.execute('PRAGMA table_info(product_edition)')}):
            for edition in db.execute('SELECT * FROM product_edition'):
                values=json.loads(edition['metadata_json'])
                for field,value in values.items():
                    expected=canonical(value)
                    if not db.execute('SELECT 1 FROM field_selection WHERE entity_type=\'product\' AND entity_id=? AND field_name=? AND normalized_value=? AND is_current=1 AND selected_assertion_id IS NOT NULL',(edition['product_id'],'edition.'+field,expected)).fetchone():
                        checks['canonical_fields']=False
                        errors.append({'product_edition_without_current_assertion':[edition['product_id'],field]})
        for genre in db.execute('SELECT * FROM movie_genre'):
            # Bound selections by the same entity and field as the assertion.
            # This uses ix_selection_entity instead of scanning every selection
            # once per genre while preserving the original evidence predicate.
            evidence = db.execute('SELECT 1 FROM field_assertion a JOIN field_selection fs ON fs.selected_assertion_id=a.assertion_id AND fs.entity_type=a.entity_type AND fs.entity_id=a.entity_id AND fs.field_name=a.field_name JOIN source_record s USING(source_record_id) WHERE a.assertion_id=? AND a.entity_type=\'movie\' AND a.entity_id=? AND a.field_name=\'genres\' AND a.normalized_value=? AND fs.is_current=1 AND s.is_current=1', (genre['assertion_id'], genre['movie_id'], canonical(genre['genre']))).fetchone()
            if not evidence:
                checks['member_evidence'] = False
                errors.append({'genre_without_evidence': dict(genre)})
        # All current source credits must retain an original same-role member assertion.
        for credit in db.execute('SELECT mp.* FROM movie_person mp JOIN source_record s USING(source_record_id) WHERE s.is_current=1'):
            field = {'director': 'directors', 'cast': 'cast', 'starring': 'starring'}[credit['role']]
            evidence = db.execute('SELECT 1 FROM field_assertion WHERE entity_type=\'movie\' AND entity_id=? AND field_name=? AND normalized_value=? AND source_record_id=? AND rule_version=? AND stage=\'normalized\'', (credit['movie_id'], field, canonical(credit['person_id']), credit['source_record_id'], credit['rule_version'])).fetchone()
            if not evidence:
                checks['member_evidence'] = False
                errors.append({'credit_without_member_evidence': dict(credit)})
        for mapping in db.execute('SELECT pm.* FROM product_movie pm JOIN source_record s USING(source_record_id) WHERE s.is_current=1'):
            evidence = db.execute('SELECT 1 FROM field_assertion WHERE entity_type=\'product\' AND entity_id=? AND field_name=\'movie_ids\' AND normalized_value=? AND source_record_id=? AND rule_version=? AND stage=\'normalized\'',
                                  (mapping['product_id'], canonical(mapping['movie_id']), mapping['source_record_id'], mapping['rule_version'])).fetchone()
            if not evidence:
                checks['member_evidence'] = False
                errors.append({'mapping_without_identity_evidence': dict(mapping)})
        for field in ('directors', 'cast', 'starring'):
            for selection in db.execute('SELECT * FROM field_selection WHERE entity_type=\'movie\' AND field_name=? AND is_current=1 AND selected_assertion_id IS NOT NULL', (field,)):
                person_id = json.loads(selection['normalized_value'])
                selected_assertion = db.execute('SELECT source_record_id FROM field_assertion WHERE assertion_id=?', (selection['selected_assertion_id'],)).fetchone()
                if not db.execute('SELECT 1 FROM movie_person mp JOIN source_record s USING(source_record_id) WHERE mp.movie_id=? AND mp.person_id=? AND mp.source_record_id=? AND mp.rule_version=? AND s.is_current=1',
                                  (selection['entity_id'], person_id, selected_assertion['source_record_id'], selection['rule_version'])).fetchone():
                    checks['member_evidence'] = False
                    errors.append({'current_person_member_selection_without_relationship': [selection['selection_id'], person_id]})
    return {'passed': all(checks.values()), 'checks': checks, 'counts': counts, 'errors': errors,
            'scope': 'Canonical fields and current evidence; synthetic approval applies only to an isolated fixture database.'}


def finalize_ucsd_feed(db_path: str | Path, file_sha256: str, rule_version: str = '1.0.0') -> dict:
    """Retire removed stable source slots only after a complete verified feed.

    Every membership row must match an integrated current immutable source with
    its raw evidence hash and current normalization rule. Partial imports cannot
    withdraw data. Decisions/assertions/relations remain immutable history.
    """
    if not re.fullmatch(r'[a-f0-9]{64}', file_sha256):
        raise ValueError('Expected full lowercase metadata file SHA-256')
    with connection(db_path) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA.read_text(encoding='utf-8'))
        feed = db.execute('SELECT * FROM metadata_file WHERE file_sha256=?', (file_sha256,)).fetchone()
        if not feed or feed['status'] not in ('complete', 'completed') or feed['gzip_verified'] != 1:
            raise ValueError('Feed must be fully imported with successful gzip CRC verification')
        missing = db.execute('''
          SELECT m.source_id FROM metadata_feed_member m
          JOIN metadata_product p ON p.source_id=m.raw_evidence_id
          WHERE m.file_sha256=? AND NOT EXISTS (
            SELECT 1 FROM source_record s JOIN source_integration i USING(source_record_id)
            WHERE s.source_id=m.source_id AND s.source_kind='ucsd_2018' AND s.is_current=1
              AND s.snapshot_sha256=p.snapshot_sha256 AND i.rule_version=?
          ) LIMIT 10
        ''', (file_sha256, rule_version)).fetchall()
        if missing:
            raise ValueError('Cannot finalize partial integration; missing source members: ' + ','.join(r[0] for r in missing))
        members = db.execute('SELECT COUNT(*) FROM metadata_feed_member WHERE file_sha256=?', (file_sha256,)).fetchone()[0]
        if members != feed['matched_count']:
            raise ValueError('Feed membership count does not match verified matched_count')
        retired = db.execute('''
          SELECT source_record_id FROM source_record s WHERE source_kind='ucsd_2018' AND is_current=1
           AND EXISTS (SELECT 1 FROM metadata_feed_member history WHERE history.source_id=s.source_id)
           AND NOT EXISTS (SELECT 1 FROM metadata_feed_member m WHERE m.file_sha256=? AND m.source_id=s.source_id)
        ''', (file_sha256,)).fetchall()
        run_id = 'entity_sync_' + uuid.uuid4().hex
        db.execute('INSERT INTO entity_run(run_id,rule_version,input_path,input_sha256,started_at,status) VALUES (?,?,?,?,?,?)',
                   (run_id, rule_version, 'metadata_feed_member', file_sha256, now(), 'running'))
        integrator = Integrator(db, run_id, rule_version)
        for row in retired:
            for affected in db.execute('SELECT DISTINCT entity_type,entity_id FROM field_assertion WHERE source_record_id=?', (row[0],)):
                integrator.touched.add(tuple(affected))
            db.execute('UPDATE source_record SET is_current=0 WHERE source_record_id=?', (row[0],))
        for kind, entity in sorted(integrator.touched):
            integrator.select(kind, entity)
        db.execute('INSERT OR REPLACE INTO entity_feed_sync VALUES (?,?,?,?,?,?,?)',
                   ('ucsd_2018', file_sha256, rule_version, members, len(retired), run_id, now()))
        db.execute('UPDATE entity_run SET status=\'completed\',finished_at=?,updated_count=? WHERE run_id=?',
                   (now(), integrator.counts['updated_count'], run_id))
        return {'run_id': run_id, 'file_sha256': file_sha256, 'member_count': members,
                'retired_count': len(retired), 'updated_fields': integrator.counts['updated_count'], 'status': 'completed'}
