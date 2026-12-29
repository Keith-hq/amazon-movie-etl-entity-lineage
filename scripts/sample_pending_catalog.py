"""Freeze a stratified, reproducible ASIN sample and locate local review evidence."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / 'dw_project/data/course_v3/verified/dw_relational.sqlite'
ODS = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
SEED = 'course-v3-pending-catalog-audit-v1'
SOURCES = {
    'kaggle': ('sup_kaggle_product', 'title,category'),
    'ucsd_all': ('sup_ucsd_all_product', 'title,categories_json,brand,description'),
    'snap_2006': ('sup_snap_2006_product', 'title,product_group,source_record_id,source_url'),
    'snap_2014': ('sup_snap_2014_product', 'title,categories_json,description,line_number,source_url'),
    'ucsd_2018': ('metadata_product', 'title,classification_evidence,source_id,normalized_json'),
    'amazon_page': ('sup_page_product', 'title,final_url,content_sha256,parsed_json'),
    'amazon_reader': ('sup_reader_product', 'title,target_url,content_sha256,parsed_json'),
}


def readonly(path):
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    return con


def band(count):
    if count >= 100:
        return '100+'
    if count >= 10:
        return '10–99'
    return '1–9'


def freeze(database, n, seed):
    strata = defaultdict(list)
    with closing(readonly(database)) as conn:
        for row in conn.execute("""
            SELECT d.product_id,c.reviews,d.reason,d.sources_json
            FROM catalog_decision d JOIN catalog_review_coverage c USING (product_id)
            WHERE d.classification='uncertain'
        """):
            asin, reviews, reason, sources = row
            sources = json.loads(sources)
            criteria = (band(reviews), bool(sources))
            fingerprint = hashlib.sha256(f'{seed}:{asin}'.encode()).hexdigest()
            strata[criteria].append((fingerprint, asin, reviews, reason, sources))
    groups, sample = [], []
    for i, level in enumerate(('100+', '10–99', '1–9'), 1):
        for observed in (True, False):
            group = f'{i}' + ('A' if observed else 'B')
            pool = strata[(level, observed)]
            if len(pool) < n:
                raise ValueError(f'Insufficient records in stratum {group}')
            groups.append({'stratum': group, 'review_band': level, 'catalog_record': observed,
                           'population_asins': len(pool), 'population_review_rows': sum(item[2] for item in pool),
                           'sample_n': n})
            for rank, (key, asin, reviews, reason, sources) in enumerate(sorted(pool)[:n], 1):
                sample.append({'sample_id': f'{group}-{rank:02}', 'stratum': group, 'asin': asin,
                               'review_rows': reviews, 'snapshot_reason': reason,
                               'catalog_sources': sources, 'sample_key': key})
    return groups, sample


def gather(ods, sample):
    with closing(readonly(ods)) as conn:
        for entry in sample:
            asin = entry['asin']
            catalog = {}
            for name, (table, columns) in SOURCES.items():
                rows = [dict(row) for row in conn.execute(
                    f'SELECT {columns} FROM {table} WHERE product_id=? ORDER BY {columns.split(",")[0]} LIMIT 3', (asin,))]
                if rows:
                    catalog[name] = rows
            for name, query in (
                ('ucsd_2023_parent', '''
                    SELECT s.parent_asin,s.raw_json,s.line_number,f.url
                    FROM sup_inventory_candidate i JOIN sup_parent_record s USING(source_id)
                    JOIN sup_source_file f ON f.sha256=s.source_sha256
                    WHERE i.product_id=? ORDER BY s.line_number LIMIT 2'''),
                ('ucsd_2023_review_parent', '''
                    SELECT parent_asin,metadata_url,metadata_line,parent_metadata_json
                    FROM sup_review_parent_lineage WHERE product_id=? ORDER BY metadata_line LIMIT 2'''),
            ):
                rows = [dict(row) for row in conn.execute(query, (asin,))]
                if rows:
                    catalog[name] = rows
            reviews = [dict(r) for r in conn.execute("""
                SELECT source_review_id,record_number,substr(review_time_utc,1,10) AS review_date,
                       summary,substr(review_text,1,620) AS excerpt
                FROM review WHERE product_id=?
                ORDER BY helpful_votes DESC,record_number LIMIT 4
            """, (asin,))]
            yield {**entry, 'catalog_records': catalog, 'review_examples': reviews}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rel', type=Path, default=RELEASE)
    parser.add_argument('--ods', type=Path, default=ODS)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--private-evidence', type=Path)
    parser.add_argument('--per-stratum', type=int, default=10)
    parser.add_argument('--seed', default=SEED)
    args = parser.parse_args()
    if args.per_stratum < 1:
        parser.error('--per-stratum must be positive')
    groups, rows = freeze(args.rel, args.per_stratum, args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = {'seed': args.seed, 'snapshot': args.rel.name,
                'sampling': 'Sort each stratum by SHA-256(seed:ASIN), then take the first n',
                'groups': groups}
    (args.out / 'sampling.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    with (args.out / 'sample.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        fields = list(rows[0])
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows([dict(row, catalog_sources='|'.join(row['catalog_sources'])) for row in rows])
    if args.private_evidence:
        with args.private_evidence.open('w', encoding='utf-8') as stream:
            for evidence in gather(args.ods, rows):
                stream.write(json.dumps(evidence, ensure_ascii=False) + '\n')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
