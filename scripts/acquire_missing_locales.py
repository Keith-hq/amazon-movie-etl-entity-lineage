"""Fallback acquisition for ASINs whose amazon.com page returns 404.

Amazon catalogues differ by marketplace.  An ASIN that is gone from amazon.com
can still have a live product page on another Amazon locale.  Each attempt is
recorded with its host so the evidence remains explicit about the marketplace.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
import urllib.robotparser

import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
DEFAULT_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
HOSTS = ('www.amazon.co.uk', 'www.amazon.ca', 'www.amazon.com.au',
         'www.amazon.de', 'www.amazon.fr', 'www.amazon.it', 'www.amazon.es', 'www.amazon.co.jp')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def target_not_found(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        existing = tables(con)
        covered = set()
        for table in ('sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
                      'sup_review_parent_link', 'sup_page_product'):
            if table in existing:
                covered |= {row[0] for row in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        rows = con.execute("SELECT product_id FROM product WHERE crawl_status='not_found' ORDER BY product_id").fetchall()
    return [row[0] for row in rows if row[0] not in covered]


def load_done(path: Path) -> set[str]:
    done = set()
    if path.exists():
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get('crawl_status') in ('success', 'not_found'):
                    done.add(row['product_id'])
    return done


def make_session(headers):
    session = requests.Session()
    session.headers.update(headers)
    session.mount('https://', HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0))
    return session


def save_snapshot(snapshot_dir: Path, body: bytes):
    digest = sha256_bytes(body)
    path = snapshot_dir / digest[:2] / (digest + '.html.gz')
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_bytes(gzip.compress(body, compresslevel=6))
        temp.replace(path)
    return digest, str(path)


class Gate:
    def __init__(self):
        self.lock = threading.Lock()
        self.pause_until = 0.0
        self.blocked = 0

    def wait(self):
        while True:
            with self.lock:
                remaining = self.pause_until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 2.0))

    def signal_block(self):
        with self.lock:
            self.blocked += 1
            self.pause_until = max(self.pause_until, time.monotonic() + min(120, 15 * self.blocked))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'reports/page_acquisition_20261224/locales')
    parser.add_argument('--workers', type=int, default=12)
    parser.add_argument('--delay', type=float, default=0.25)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--user-agent', default=DEFAULT_UA)
    args = parser.parse_args()

    from amazon_etl.crawler import parse_product_page

    args.output_dir.mkdir(parents=True, exist_ok=True)
    outcomes = args.output_dir / 'outcomes.jsonl'
    snapshots = args.raw / 'product_pages'
    snapshots.mkdir(parents=True, exist_ok=True)
    headers = {'User-Agent': args.user_agent, 'Accept-Language': 'en-US,en;q=0.9',
               'Accept': 'text/html,application/xhtml+xml'}

    # Per-host robots check; a host that fails the check is skipped, not assumed open.
    approved = []
    for host in HOSTS:
        try:
            response = requests.get(f'https://{host}/robots.txt', headers=headers, timeout=30)
            response.raise_for_status()
            robots = urllib.robotparser.RobotFileParser()
            robots.parse(response.text.splitlines())
            if robots.can_fetch(args.user_agent, f'https://{host}/dp/B000000743'):
                approved.append(host)
        except requests.RequestException as exc:
            print(f'skip {host}: robots unavailable: {exc}', flush=True)
    if not approved:
        raise SystemExit('no approved Amazon locale hosts')
    print('approved hosts:', ','.join(approved), flush=True)

    target = target_not_found(args.db)
    done = load_done(outcomes)
    pending = [asin for asin in target if asin not in done]
    if args.limit is not None:
        pending = pending[:args.limit]
    print(f'target={len(target)} already_done={len(done)} pending={len(pending)}', flush=True)
    if not pending:
        return

    gate = Gate()
    local = threading.local()

    def session():
        value = getattr(local, 'session', None)
        if value is None:
            value = make_session(headers)
            local.session = value
        return value

    def work(asin: str):
        gate.wait()
        last = None
        for host in approved:
            try:
                response = session().get(f'https://{host}/dp/{asin}', timeout=45)
            except requests.RequestException as exc:
                last = {'product_id': asin, 'crawl_status': 'blocked', 'crawl_reason': f'request_error:{type(exc).__name__}',
                        'http_status': 0, 'locale_host': host, 'fetched_at': now(), 'user_agent': args.user_agent}
                continue
            status, body, final_url = response.status_code, response.content, response.url
            if status == 404:
                last = {'product_id': asin, 'crawl_status': 'not_found', 'crawl_reason': 'http_not_found',
                        'http_status': 404, 'locale_host': host, 'final_url': final_url, 'fetched_at': now(),
                        'user_agent': args.user_agent}
                continue
            parsed = parse_product_page(body, asin, final_url, status, allowed_hosts=tuple(approved))
            digest, path = save_snapshot(snapshots, body)
            outcome = {'product_id': asin, 'crawl_status': parsed['crawl_status'], 'crawl_reason': parsed['crawl_reason'],
                       'http_status': status, 'final_url': final_url, 'locale_host': host, 'fetched_at': now(),
                       'content_sha256': digest, 'snapshot_path': path, 'title': parsed.get('title'),
                       'classification': parsed.get('classification'), 'user_agent': args.user_agent, 'parsed': parsed}
            if parsed['crawl_status'] == 'success':
                time.sleep(args.delay)
                return outcome
            if parsed['crawl_status'] == 'blocked':
                gate.signal_block()
            last = outcome
        time.sleep(args.delay)
        return last or {'product_id': asin, 'crawl_status': 'blocked', 'crawl_reason': 'no_locale_attempted',
                        'fetched_at': now(), 'user_agent': args.user_agent}

    count = 0
    with outcomes.open('a', encoding='utf-8', newline='\n') as out, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(work, asin): asin for asin in pending}
        for future in as_completed(futures):
            try:
                outcome = future.result()
            except Exception as exc:
                outcome = {'product_id': futures[future], 'crawl_status': 'blocked',
                           'crawl_reason': f'worker_error:{type(exc).__name__}', 'fetched_at': now(),
                           'user_agent': args.user_agent}
            out.write(json.dumps(outcome, ensure_ascii=False, separators=(',', ':')) + '\n')
            out.flush()
            count += 1
            if count % 200 == 0:
                print(f'completed={count}/{len(pending)} blocked_signals={gate.blocked} at={now()}', flush=True)
    print(f'finished={count} blocked_signals={gate.blocked} at={now()}', flush=True)


if __name__ == '__main__':
    main()
