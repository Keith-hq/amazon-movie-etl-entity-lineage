"""Report source coverage after integrating acquired product pages."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
SOURCE_TABLES = (
    'sup_historical_record',
    'sup_inventory_candidate',
    'sup_snap_2006_product',
    'sup_review_parent_link',
    'sup_page_product',
    'sup_snap_2014_product',
    'sup_reader_product',
    'sup_kaggle_product',
    'sup_ucsd_all_product',
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'reports/page_acquisition_20261224')
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {}
        covered = set()
        for table in SOURCE_TABLES:
            if table in tables:
                ids = {r[0] for r in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
                counts[table] = len(ids)
                covered |= ids
            else:
                counts[table] = 0
        total = con.execute('SELECT COUNT(*) FROM product').fetchone()[0]
        status_counts = dict(con.execute('SELECT crawl_status, COUNT(*) FROM product GROUP BY 1').fetchall())
        page_titles = con.execute('SELECT COUNT(*) FROM sup_page_product WHERE title IS NOT NULL').fetchone()[0] if 'sup_page_product' in tables else 0
        residual = con.execute(
            "SELECT product_id, crawl_status, crawl_reason FROM product "
            "WHERE crawl_status <> 'success' ORDER BY product_id").fetchall()
        residual = [row for row in residual if row[0] not in covered]
        summary = {
            'generated_at': datetime.now(timezone.utc).isoformat(),
            'total_products': total,
            'source_covered_products': counts,
            'covered_union': len(covered),
            'uncovered_products': total - len(covered),
            'product_status_counts': status_counts,
            'page_products_with_title': page_titles,
            'residual_missing_products': len(residual),
            'scope': 'Coverage is a distinct product_id count across source evidence tables; a source record is not a confirmed work mapping.',
        }
        (args.output_dir / 'coverage.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        with (args.output_dir / 'residual_missing.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['product_id', 'crawl_status', 'crawl_reason'])
            writer.writerows(residual)
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
