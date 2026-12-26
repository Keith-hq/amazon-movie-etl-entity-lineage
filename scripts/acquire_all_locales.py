"""Acquire missing product pages from Amazon locale marketplaces.

Amazon.com rate-limits this client aggressively.  Locale marketplaces keep
separate request counters, so a per-host limiter lets the crawl continue while
keeping each host below the rate that produced verification pages.  The ASIN
is the same identifier in every marketplace; the evidence row records the host
that actually served the page.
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
LOCALES = ('www.amazon.co.uk', 'www.amazon.de', 'www.amazon.fr', 'www.amazon.it',
           'www.amazon.es', 'www.amazon.ca', 'www.amazon.com.au', 'www.amazon.co.jp')
FINAL_HOST = 'www.amazon.com'
SOURCE_TABLES = ('sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
                 'sup_review_parent_link', 'sup_page_product', 'sup_snap_2014_product')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def compute_target(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        existing = tables(con)
        covered = set()
        for table in SOURCE_TABLES:
            if table in existing:
                covered |= {row[0] for row in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        rows = con.execute("SELECT product_id FROM product WHERE crawl_status <> 'success' ORDER BY product_id").fetchall()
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


class HostState:
    def __init__(self, host: str, interval: float):
        self.host = host
        self.interval = interval
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.blocked_until = 0.0
        self.blocks = 0

    def blocked(self) -> bool:
        with self.lock:
            return time.monotonic() < self.blocked_until

    def acquire(self):
        while True:
            with self.lock:
                current = time.monotonic()
                wait = max(self.next_at, self.blocked_until) - current
                if wait <= 0:
                    self.next_at = current + self.interval
                    return
            time.sleep(min(wait, 1.0))

    def block(self):
        with self.lock:
            self.blocks += 1
            self.blocked_until = max(self.blocked_until, time.monotonic() + 90)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'reports/page_acquisition_20261224/locales_all')
    parser.add_argument('--workers', type=int, default=40)
    parser.add_argument('--interval', type=float, default=0.4, help='Minimum seconds between requests to one host.')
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

    approved = []
    for host in LOCALES + (FINAL_HOST,):
        try:
            response = requests.get(f'https://{host}/robots.txt', headers=headers, timeout=30)
            response.raise_for_status()
            robots = urllib.robotparser.RobotFileParser()
            robots.parse(response.text.splitlines())
            if robots.can_fetch(args.user_agent, f'https://{host}/dp/B000000743'):
                approved.append(host)
            else:
                print(f'skip {host}: robots disallows product path', flush=True)
        except requests.RequestException as exc:
            print(f'skip {host}: robots unavailable: {type(exc).__name__}', flush=True)
    if not approved:
        raise SystemExit('no approved Amazon hosts')
    print('approved hosts:', ','.join(approved), flush=True)

    target = compute_target(args.db)
    done = load_done(outcomes)
    pending = [asin for asin in target if asin not in done]
    if args.limit is not None:
        pending = pending[:args.limit]
    print(f'target={len(target)} already_done={len(done)} pending={len(pending)}', flush=True)
    if not pending:
        return

    intervals = {host: args.interval for host in approved}
    for stricter in ('www.amazon.com', 'www.amazon.ca', 'www.amazon.co.jp'):
        if stricter in intervals:
            intervals[stricter] = max(intervals[stricter], 1.0)
    states = {host: HostState(host, intervals[host]) for host in approved}
    allowed_hosts = tuple(approved) + tuple(h[4:] for h in approved if h.startswith('www.'))
    local = threading.local()

    def session():
        value = getattr(local, 'session', None)
        if value is None:
            value = make_session(headers)
            local.session = value
        return value

    def work(asin: str, start_index: int):
        # Measured priority: .com.au and .es have the highest yield; numeric
        # ASINs beginning 0/5 are strongest on .es, B0 ASINs on .com.au.
        priority = ['www.amazon.com.au', 'www.amazon.es', 'www.amazon.co.jp', 'www.amazon.co.uk',
                    'www.amazon.ca', 'www.amazon.de', 'www.amazon.fr', 'www.amazon.it']
        if asin[0] in '05':
            priority = ['www.amazon.es', 'www.amazon.com.au'] + [h for h in priority if h not in
                       ('www.amazon.es', 'www.amazon.com.au')]
        order = [h for h in priority if h in states] + [FINAL_HOST]
        order = [h for h in order if h in states]
        attempts = []
        # Never turn a global host pause into a queue-wide blocked result.
        while order and all(states[h].blocked() for h in order):
            time.sleep(5.0)
        pending = list(order)
        rounds = 0
        while pending and rounds < 1:
            rounds += 1
            for host in list(pending):
                state = states[host]
                if state.blocked():
                    continue
                state.acquire()
                try:
                    response = session().get(f'https://{host}/dp/{asin}', timeout=45)
                except requests.RequestException as exc:
                    attempts.append({'host': host, 'status': 0, 'crawl_status': 'blocked', 'reason': type(exc).__name__})
                    continue
                status, body, final_url = response.status_code, response.content, response.url
                if status == 404:
                    attempts.append({'host': host, 'status': 404, 'crawl_status': 'not_found', 'reason': 'http_not_found'})
                    pending.remove(host)
                    continue
                if status in (429, 500, 502, 503, 504):
                    state.block()
                    attempts.append({'host': host, 'status': status, 'crawl_status': 'blocked', 'reason': f'http_{status}'})
                    continue
                parsed = parse_product_page(body, asin, final_url, status, allowed_hosts=allowed_hosts)
                digest, path = save_snapshot(snapshots, body)
                record = {'product_id': asin, 'crawl_status': parsed['crawl_status'], 'crawl_reason': parsed['crawl_reason'],
                          'http_status': status, 'final_url': final_url, 'locale_host': host, 'fetched_at': now(),
                          'content_sha256': digest, 'snapshot_path': path, 'title': parsed.get('title'),
                          'classification': parsed.get('classification'), 'user_agent': args.user_agent,
                          'parsed': parsed, 'attempts': attempts}
                if parsed['crawl_status'] == 'success':
                    return record
                if parsed['crawl_status'] == 'blocked':
                    state.block()
                    attempts.append({'host': host, 'status': status, 'crawl_status': parsed['crawl_status'],
                                     'reason': parsed['crawl_reason']})
                    continue
                # A 200 page without a valid title is not retried on this host.
                attempts.append({'host': host, 'status': status, 'crawl_status': parsed['crawl_status'],
                                 'reason': parsed['crawl_reason']})
                pending.remove(host)
        all_not_found = (len(attempts) >= len(order)
                         and all(a.get('crawl_status') == 'not_found' for a in attempts))
        return {'product_id': asin,
                'crawl_status': 'not_found' if all_not_found else 'blocked',
                'crawl_reason': 'all_hosts_not_found' if all_not_found else 'all_hosts_blocked_or_failed',
                'http_status': 404 if all_not_found else 0,
                'final_url': None, 'locale_host': None, 'fetched_at': now(),
                'title': None, 'classification': 'uncertain', 'user_agent': args.user_agent,
                'attempts': attempts}

    count = 0
    with outcomes.open('a', encoding='utf-8', newline='\n') as out, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(work, asin, index): asin for index, asin in enumerate(pending)}
        for future in as_completed(futures):
            try:
                record = future.result()
            except Exception as exc:
                record = {'product_id': futures[future], 'crawl_status': 'blocked',
                          'crawl_reason': f'worker_error:{type(exc).__name__}', 'fetched_at': now(),
                          'user_agent': args.user_agent}
            out.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
            out.flush()
            count += 1
            if count % 500 == 0:
                blocked_hosts = ','.join(h for h, s in states.items() if s.blocked()) or '-'
                print(f'completed={count}/{len(pending)} blocked_hosts={blocked_hosts} at={now()}', flush=True)
    print(f'finished={count} at={now()}', flush=True)


if __name__ == '__main__':
    main()
