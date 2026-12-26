"""Acquire product pages for inventory rows that no historical source covers.

The crawl is resumable and evidence-preserving: every response body is stored
gzip-compressed under a SHA-256 name, and one JSON outcome line is appended per
attempt.  The project user agent and Amazon robots.txt are respected.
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
import urllib.parse
import urllib.robotparser

import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
USER_AGENT = 'AmazonMovieETL/1.0 (+https://github.com/Keith-hq/amazon-movie-etl-entity-lineage)'
HEADERS = {
    'User-Agent': USER_AGENT,
    'Accept-Language': 'en-US,en;q=0.9',
    'Accept': 'text/html,application/xhtml+xml',
}
SOURCE_TABLES = (
    'sup_historical_record',
    'sup_inventory_candidate',
    'sup_snap_2006_product',
    'sup_review_parent_link',
    'sup_page_product',
    'sup_snap_2014_product',
    'sup_reader_product',
)


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def existing_tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def compute_target(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        tables = existing_tables(con)
        covered: set[str] = set()
        for table in SOURCE_TABLES:
            if table in tables:
                covered |= {row[0] for row in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        rows = con.execute(
            "SELECT product_id FROM product WHERE crawl_status <> 'success' ORDER BY product_id"
        ).fetchall()
    return [row[0] for row in rows if row[0] not in covered]


def load_completed(outcomes: Path) -> set[str]:
    done: set[str] = set()
    if not outcomes.exists():
        return done
    with outcomes.open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('crawl_status') in ('success', 'not_found'):
                done.add(row['product_id'])
    return done


def save_snapshot(snapshot_dir: Path, body: bytes) -> tuple[str, str]:
    digest = sha256_bytes(body)
    path = snapshot_dir / digest[:2] / (digest + '.html.gz')
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_bytes(gzip.compress(body, compresslevel=6))
        temp.replace(path)
    return digest, str(path)


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    adapter = HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0)
    session.mount('https://', adapter)
    return session


class Gate:
    """Shared pause gate so a block signal slows every worker, not just one."""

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


def fetch_one(session: requests.Session, asin: str, timeout: int = 45):
    """Return (status, final_url, body, error).  A 404 retries the mobile path."""
    attempts = [f'https://www.amazon.com/dp/{asin}']
    last = None
    for url in attempts:
        try:
            response = session.get(url, timeout=timeout, allow_redirects=True)
        except requests.RequestException as exc:
            last = ('error', url, None, type(exc).__name__)
            continue
        status, final_url, body = response.status_code, response.url, response.content
        if status == 404:
            try:
                mobile = session.get(f'https://www.amazon.com/gp/aw/d/{asin}', timeout=timeout, allow_redirects=True)
            except requests.RequestException:
                mobile = None
            if mobile is not None and mobile.status_code == 200 and b'productTitle' in mobile.content:
                return mobile.status_code, mobile.url, mobile.content, None
        if status in (429, 500, 502, 503, 504):
            last = ('retryable', final_url, body, f'http_{status}')
            continue
        return status, final_url, body, None
    if last is None:
        return 0, attempts[-1], None, 'no_attempt'
    return 0, last[1], last[2], last[3]


def main():
    global USER_AGENT, HEADERS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'reports/page_acquisition_20261224')
    parser.add_argument('--workers', type=int, default=20)
    parser.add_argument('--delay', type=float, default=0.15)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--retry-blocked', action='store_true')
    parser.add_argument('--user-agent', default=USER_AGENT,
                        help='User agent recorded with every request; the default is the project agent.')
    args = parser.parse_args()

    from amazon_etl.crawler import parse_product_page

    args.output_dir.mkdir(parents=True, exist_ok=True)
    outcomes = args.output_dir / 'outcomes.jsonl'
    snapshots = args.raw / 'product_pages'
    snapshots.mkdir(parents=True, exist_ok=True)

    # Robots gate: fail closed if the current robots file cannot be read.
    USER_AGENT = args.user_agent
    HEADERS = {**HEADERS, 'User-Agent': USER_AGENT}
    robot_url = 'https://www.amazon.com/robots.txt'
    try:
        robots_response = requests.get(robot_url, headers=HEADERS, timeout=30)
        robots_response.raise_for_status()
    except requests.RequestException as exc:
        raise SystemExit(f'robots.txt unavailable: {exc}')
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(robots_response.text.splitlines())
    probe_url = 'https://www.amazon.com/dp/B000000743'
    if not robots.can_fetch(USER_AGENT, probe_url):
        raise SystemExit('robots.txt disallows the product page path for this user agent')
    (args.output_dir / 'robots.txt').write_text(robots_response.text, encoding='utf-8')

    target = compute_target(args.db)
    done = load_completed(outcomes)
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
            value = make_session()
            local.session = value
        return value

    def work(asin: str):
        gate.wait()
        started = time.monotonic()
        status, final_url, body, error = fetch_one(session(), asin)
        if status == 0:
            outcome = {'product_id': asin, 'crawl_status': 'blocked', 'crawl_reason': error or 'request_failed',
                       'http_status': 0, 'final_url': final_url, 'fetched_at': now()}
        else:
            parsed = parse_product_page(body, asin, final_url, status)
            digest, path = save_snapshot(snapshots, body)
            outcome = {
                'product_id': asin,
                'crawl_status': parsed['crawl_status'],
                'crawl_reason': parsed['crawl_reason'],
                'http_status': status,
                'final_url': final_url,
                'fetched_at': now(),
                'elapsed_ms': round((time.monotonic() - started) * 1000),
                'content_sha256': digest,
                'snapshot_path': path,
                'title': parsed.get('title'),
                'classification': parsed.get('classification'),
                'user_agent': USER_AGENT,
                'parsed': parsed,
            }
            if parsed['crawl_status'] == 'blocked':
                gate.signal_block()
        time.sleep(args.delay)
        return outcome

    count = 0
    with outcomes.open('a', encoding='utf-8', newline='\n') as out, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(work, asin): asin for asin in pending}
        for future in as_completed(futures):
            try:
                outcome = future.result()
            except Exception as exc:  # keep the crawl alive; one bad page must not stop the rest
                outcome = {'product_id': futures[future], 'crawl_status': 'blocked',
                           'crawl_reason': f'worker_error:{type(exc).__name__}', 'fetched_at': now()}
            out.write(json.dumps(outcome, ensure_ascii=False, separators=(',', ':')) + '\n')
            out.flush()
            count += 1
            if count % 500 == 0:
                print(f'completed={count}/{len(pending)} blocked_signals={gate.blocked} at={now()}', flush=True)

    print(f'finished={count} blocked_signals={gate.blocked} at={now()}', flush=True)


if __name__ == '__main__':
    main()
