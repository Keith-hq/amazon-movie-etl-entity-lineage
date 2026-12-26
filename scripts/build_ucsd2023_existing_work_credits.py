"""Extract source-backed IMDb credits for works already mapped in the warehouse.

The UCSD parent-product match is only used to discover candidate credits. An
IMDb principals or crew row independently establishes each work-person role.
This script never changes the production database or labels a person as starring.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / 'reports/ucsd2023_20261214'
INPUT = REPORTS / 'imdb_work_candidates.jsonl'
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
OUTPUT = REPORTS / 'existing_work_new_credits.jsonl'
SUMMARY = REPORTS / 'existing_work_new_credits_summary.json'


def row_hash_matches(evidence: dict) -> bool:
    raw = evidence.get('raw_tsv')
    return isinstance(raw, str) and hashlib.sha256((raw + '\n').encode('utf-8')).hexdigest() == evidence.get('raw_record_sha256')


def main() -> None:
    if OUTPUT.exists() or SUMMARY.exists():
        raise FileExistsError('Refusing to overwrite previous credit evidence')
    expected = json.loads((REPORTS / 'imdb_work_candidates_summary.json').read_text(encoding='utf-8'))
    with INPUT.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if digest != expected['output_sha256']:
        raise ValueError('IMDb candidates differ from the completed source scan')

    with closing(sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        work_ids = {imdb: movie for movie, imdb in db.execute('SELECT movie_id, imdb_id FROM movie WHERE imdb_id IS NOT NULL')}
        existing = {(movie, person, role) for movie, person, role in db.execute('''
            SELECT mp.movie_id, p.external_id, mp.role
            FROM movie_person mp JOIN person p ON p.person_id=mp.person_id
            WHERE p.external_id IS NOT NULL
        ''')}

    counts = Counter()
    selected = {}
    conflicts = []
    with INPUT.open(encoding='utf-8') as stream:
        for line in stream:
            candidate = json.loads(line)
            status = candidate['existing_mapping_comparison']
            if status == 'conflicts_with_existing_mapping':
                conflicts.append({'product_id': candidate['product_id'], 'imdb_id': candidate['imdb_id'],
                                  'existing_mapping_imdb_ids': candidate['existing_mapping_imdb_ids'],
                                  'metadata_record_number': candidate['metadata_record_number'],
                                  'metadata_raw_record_sha256': candidate['metadata_raw_record_sha256']})
                continue
            if status != 'consistent_with_existing_mapping':
                continue
            counts['consistent_product_candidates'] += 1
            imdb = candidate['imdb_id']
            movie_id = work_ids.get(imdb)
            if not movie_id or candidate['existing_mapping_imdb_ids'] != [imdb]:
                raise ValueError('Consistent candidate does not uniquely identify an existing work')
            for kind, role in (('actors', 'cast'), ('directors', 'director')):
                for support in candidate['same_work_credit_evidence'][kind]:
                    person, credit = support['person'], support['credit']
                    person_id = person['nconst']
                    if credit['tconst'] != imdb or not row_hash_matches(credit) or not row_hash_matches(person):
                        raise ValueError('Invalid work, person, or IMDb source row hash')
                    if role == 'cast' and (credit['nconst'] != person_id or credit['category'] not in ('actor', 'actress')):
                        raise ValueError('IMDb principal does not establish the actor role')
                    if role == 'director' and person_id not in credit['directors'].split(','):
                        raise ValueError('IMDb crew does not establish the director role')
                    key = (movie_id, person_id, role)
                    if key in existing:
                        counts['already_present_credit_occurrences'] += 1
                        continue
                    if key in selected:
                        counts['duplicate_new_credit_occurrences'] += 1
                        continue
                    selected[key] = {
                        'movie_id': movie_id, 'imdb_id': imdb, 'person_external_id': person_id,
                        'person_name': person['primaryName'], 'role': role,
                        'billing_order': int(credit['ordering']) if role == 'cast' and credit['ordering'].isdigit() else None,
                        'imdb_person_evidence': person, 'imdb_credit_evidence': credit,
                        'source_product_id': candidate['product_id'],
                        'ucsd2023_record_number': candidate['metadata_record_number'],
                        'ucsd2023_raw_record_sha256': candidate['metadata_raw_record_sha256'],
                        'identity_basis': 'IMDb work ID already mapped in source warehouse; IMDb credit and person source rows independently establish work-person role',
                        'product_parent_identity': 'candidate_not_confirmed',
                        'human_reviewed': False,
                    }

    with OUTPUT.open('x', encoding='utf-8', newline='\n') as stream:
        for key in sorted(selected):
            stream.write(json.dumps(selected[key], ensure_ascii=False, separators=(',', ':')) + '\n')
    with OUTPUT.open('rb') as stream:
        output_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    summary = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'input_sha256': digest, 'source_database': str(DATABASE),
        **counts, 'new_unique_credits': len(selected),
        'new_cast_credits': sum(row['role'] == 'cast' for row in selected.values()),
        'new_director_credits': sum(row['role'] == 'director' for row in selected.values()),
        'works_with_new_credits': len({row['movie_id'] for row in selected.values()}),
        'existing_mapping_conflicts': conflicts,
        'output': str(OUTPUT), 'output_sha256': output_hash,
        'scope': 'Evidence for credits of already mapped IMDb works; not yet integrated into the production database and not independently human reviewed.',
    }
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
