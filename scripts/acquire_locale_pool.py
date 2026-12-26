"""Acquire missing product pages from a pooled set of Amazon locale marketplaces.

The crawler is resumable and evidence-preserving: every response body is stored
gzip-compressed under a SHA-256 name and one JSON outcome line is appended per
finished product.  Each marketplace keeps its own request spacing and cooldown
counter, so a verification page on one host only pauses that host while the
other hosts keep serving.  A product is tried on the next ready host until a
genuine page (success / not_found / parse_failed) is obtained or every host has
been attempted.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import html
import json
import os
from pathlib import Path
import random
import re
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
DEFAULT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
DEFAULT_HOSTS = (
    'www.amazon.com', 'www.amazon.co.uk', 'www.amazon.de', 'www.amazon.fr',
    'www.amazon.it', 'www.amazon.es', 'www.amazon.ca', 'www.amazon.com.au',
    'www.amazon.co.jp', 'www.amazon.nl', 'www.amazon.se', 'www.amazon.pl',
    'www.amazon.com.be', 'www.amazon.in', 'www.amazon.com.mx', 'www.amazon.com.br',
    'www.amazon.sg', 'www.amazon.ae', 'www.amazon.com.tr', 'www.amazon.sa',
    'www.amazon.eg', 'www.amazon.ie',
)
SOURCE_TABLES = (
    'sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
    'sup_review_parent_link', 'sup_page_product', 'sup_snap_2014_product',
    'sup_reader_product',
)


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
        rows = con.execute(
            "SELECT product_id FROM product WHERE crawl_status <> 'success' ORDER BY product_id"
        ).fetchall()
    return [row[0] for row in rows if row[0] not in covered]


def load_done(path: Path, approved) -> set[str]:
    """Products already settled for this host set.

    A not_found verdict is terminal only when every host approved for the
    current run answered 404; a verdict from a smaller host subset is retried
    by a wider run.
    """
    done = set()
    approved = set(approved)
    if path.exists():
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                status = row.get('crawl_status')
                if status == 'success':
                    done.add(row['product_id'])
                elif status == 'not_found':
                    answered = {a.get('host') for a in row.get('attempts') or []
                                if a.get('crawl_status') == 'not_found'}
                    if approved and approved <= answered:
                        done.add(row['product_id'])
    return done


def save_snapshot(snapshot_dir: Path, body: bytes):
    digest = sha256_bytes(body)
    path = snapshot_dir / digest[:2] / (digest + '.html.gz')
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_bytes(gzip.compress(body, compresslevel=6))
        temp.replace(path)
    return digest, str(path)


def make_session(headers, proxy_map=None):
    session = requests.Session()
    session.headers.update(headers)
    if proxy_map:
        session.proxies.update(proxy_map)
    session.mount('https://', HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0))
    return session


def parse_prime_video_fallback(body: bytes, asin: str):
    """Recognise an Amazon Prime Video detail page for the exact ASIN.

    amazon.com serves many digital-only film ASINs as /gp/video/detail/<ASIN>
    with a <title> of the form "Watch <Title> | Prime Video".  The regular
    product parser needs the physical-product ASIN markup, so this fallback
    records only the title and the canonical-URL evidence.
    """
    text = body.decode('utf-8', errors='replace')
    canonical = f'/gp/video/detail/{asin}'
    if canonical not in text:
        return None
    match = re.search(r'<title[^>]*>(.*?)</title>', text, re.S)
    if not match:
        return None
    page_title = html.unescape(re.sub(r'\s+', ' ', match.group(1))).strip()
    title_match = re.match(r'^(?:Watch\s+)?(.+?)\s*\|\s*(?:Amazon\s+)?Prime Video\s*$', page_title)
    if not title_match:
        return None
    title = title_match.group(1).strip()
    if len(title) < 2:
        return None
    return {'crawl_status': 'success', 'crawl_reason': 'prime_video_asin_page', 'classification': 'uncertain',
            'title': title, 'directors': [], 'cast': [], 'genres': [],
            'release_year': None, 'release_date': None, 'release_precision': None,
            'external_ids': {}, 'edition': {},
            'evidence': {'rule_version': 'prime-video-fallback-v1', 'target_asin': asin,
                         'primary_asins': [asin], 'breadcrumbs': 'Prime Video', 'schema_types': [],
                         'details': {}, 'page_title': page_title,
                         'canonical': f'https://www.amazon.com/gp/video/detail/{asin}'}}


class HostState:
    """Per-marketplace pacing and adaptive cooldown after verification pages."""

    def __init__(self, host: str, interval: float, cooldown: float, cooldown_max: float):
        self.host = host
        self.interval = interval
        self.cooldown = cooldown
        self.cooldown_max = cooldown_max
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.blocked_until = 0.0
        self.level = 0
        self.stats = {'requests': 0, 'success': 0, 'blocked': 0, 'not_found': 0,
                      'parse_failed': 0, 'error': 0}

    def ready_at(self) -> float:
        with self.lock:
            return max(self.next_at, self.blocked_until)

    def level_now(self) -> int:
        with self.lock:
            return self.level

    def reserve(self) -> bool:
        with self.lock:
            current = time.monotonic()
            if current < self.next_at or current < self.blocked_until:
                return False
            self.next_at = current + self.interval
            self.stats['requests'] += 1
            return True

    def on_block(self, reason: str):
        with self.lock:
            self.level = min(self.level + 1, 8)
            wait = min(self.cooldown_max, self.cooldown * (1.6 ** (self.level - 1)))
            wait *= 0.8 + 0.4 * random.random()
            self.blocked_until = max(self.blocked_until, time.monotonic() + wait)
            self.stats['blocked'] += 1

    def on_error(self):
        with self.lock:
            self.stats['error'] += 1
            self.blocked_until = max(self.blocked_until, time.monotonic() + min(self.cooldown, 20.0))

    def on_success(self):
        with self.lock:
            self.level = max(0, self.level - 1)
            self.stats['success'] += 1

    def on_soft(self, status: str):
        with self.lock:
            self.stats[status] = self.stats.get(status, 0) + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output-dir', type=Path,
                        default=ROOT / 'reports/page_acquisition_20261225/locale_pool')
    parser.add_argument('--workers', type=int, default=16)
    parser.add_argument('--interval', type=float, default=1.2,
                        help='Minimum seconds between requests to one host.')
    parser.add_argument('--cooldown', type=float, default=40.0,
                        help='Base cooldown seconds after a verification page on a host.')
    parser.add_argument('--cooldown-max', type=float, default=600.0)
    parser.add_argument('--wait-per-asin', type=float, default=300.0,
                        help='Max seconds a worker waits for a cooling host before giving up on one ASIN.')
    parser.add_argument('--time-budget', type=float, default=0.0,
                        help='Stop starting new ASINs after this many seconds (0 = no budget).')
    parser.add_argument('--max-consecutive-blocked', type=int, default=0,
                        help='Stop after this many consecutive blocked outcomes (0 = no limit).')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--shuffle-salt', default='20261225')
    parser.add_argument('--hosts', default=','.join(DEFAULT_HOSTS))
    parser.add_argument('--user-agent', default=DEFAULT_UA)
    parser.add_argument('--proxy', default=os.environ.get('ACQUIRE_PROXY', ''),
                        help='Optional HTTP(S) proxy URL, e.g. http://127.0.0.1:7897 (or set ACQUIRE_PROXY).')
    args = parser.parse_args()

    from amazon_etl.crawler import parse_product_page

    args.output_dir.mkdir(parents=True, exist_ok=True)
    outcomes = args.output_dir / 'outcomes.jsonl'
    snapshots = args.raw / 'product_pages'
    snapshots.mkdir(parents=True, exist_ok=True)
    headers = {'User-Agent': args.user_agent, 'Accept-Language': 'en-US,en;q=0.9',
               'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
    proxy = args.proxy.strip() or None
    proxy_map = {'http': proxy, 'https': proxy} if proxy else None
    print(f'proxy: {proxy or "direct"}', flush=True)

    candidates = [h.strip() for h in args.hosts.split(',') if h.strip()]
    approved = []
    for host in candidates:
        try:
            response = requests.get(f'https://{host}/robots.txt', headers=headers, timeout=30, proxies=proxy_map)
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
    done = load_done(outcomes, approved)
    pending = [asin for asin in target if asin not in done]
    pending.sort(key=lambda a: hashlib.sha256((args.shuffle_salt + '|' + a).encode()).hexdigest())
    if args.limit is not None:
        pending = pending[:args.limit]
    print(f'target={len(target)} already_done={len(done)} pending={len(pending)}', flush=True)
    if not pending:
        return

    states = {host: HostState(host, args.interval, args.cooldown, args.cooldown_max) for host in approved}
    allowed_hosts = tuple(approved) + tuple(h[4:] for h in approved if h.startswith('www.'))
    local = threading.local()
    started_wall = time.monotonic()
    deadline = started_wall + args.time_budget if args.time_budget > 0 else float('inf')

    def session():
        value = getattr(local, 'session', None)
        if value is None:
            value = make_session(headers, proxy_map)
            local.session = value
        return value

    def work(asin: str):
        if time.monotonic() >= deadline:
            return None
        rng = random.Random(hashlib.sha256((args.shuffle_salt + '#' + asin).encode()).hexdigest())
        order = list(approved)
        rng.shuffle(order)
        # Healthy hosts first; among equally healthy hosts prefer the order given on
        # the command line (amazon.com first: it carries the most complete catalogue).
        order.sort(key=lambda h: (states[h].level_now(), states[h].ready_at(), approved.index(h)))
        attempts = []
        tried = set()
        started = time.monotonic()
        give_up_at = started + args.wait_per_asin
        while True:
            host = None
            for candidate in order:
                if candidate in tried:
                    continue
                if states[candidate].reserve():
                    host = candidate
                    break
            if host is None:
                remaining = [h for h in order if h not in tried]
                if not remaining:
                    break
                if time.monotonic() >= deadline:
                    break
                earliest = min(states[h].ready_at() for h in remaining)
                wait = earliest - time.monotonic()
                if wait > 0:
                    if time.monotonic() + wait > give_up_at or time.monotonic() + wait > deadline:
                        break
                    time.sleep(min(wait, 1.0) + random.random() * 0.25)
                    continue
                continue
            tried.add(host)
            state = states[host]
            t0 = time.monotonic()
            try:
                response = session().get(f'https://{host}/dp/{asin}', timeout=45)
            except requests.RequestException as exc:
                state.on_error()
                attempts.append({'host': host, 'status': 0, 'crawl_status': 'blocked',
                                 'reason': type(exc).__name__})
                continue
            status, body, final_url = response.status_code, response.content, response.url
            elapsed_ms = round((time.monotonic() - t0) * 1000)
            if status in (404, 410):
                state.on_soft('not_found')
                attempts.append({'host': host, 'status': status, 'crawl_status': 'not_found',
                                 'reason': 'http_not_found'})
                continue
            if status in (429, 500, 502, 503, 504):
                state.on_block(f'http_{status}')
                attempts.append({'host': host, 'status': status, 'crawl_status': 'blocked',
                                 'reason': f'http_{status}'})
                continue
            parsed = parse_product_page(body, asin, final_url, status, allowed_hosts=allowed_hosts)
            if parsed['crawl_status'] == 'parse_failed' and parsed.get('crawl_reason') == 'missing_primary_asin_evidence':
                fallback = parse_prime_video_fallback(body, asin)
                if fallback is not None:
                    parsed = fallback
            digest, path = save_snapshot(snapshots, body)
            parsed_status = parsed['crawl_status']
            if parsed_status == 'success':
                state.on_success()
                return {'product_id': asin, 'crawl_status': 'success',
                        'crawl_reason': parsed['crawl_reason'], 'http_status': status,
                        'final_url': final_url, 'locale_host': host, 'fetched_at': now(),
                        'elapsed_ms': elapsed_ms, 'content_sha256': digest, 'snapshot_path': path,
                        'title': parsed.get('title'), 'classification': parsed.get('classification'),
                        'user_agent': args.user_agent, 'parsed': parsed, 'attempts': attempts}
            if parsed_status == 'blocked':
                state.on_block(parsed['crawl_reason'])
                attempts.append({'host': host, 'status': status, 'crawl_status': 'blocked',
                                 'reason': parsed['crawl_reason'], 'content_sha256': digest,
                                 'snapshot_path': path})
                continue
            state.on_soft(parsed_status)
            attempts.append({'host': host, 'status': status, 'crawl_status': parsed_status,
                             'reason': parsed['crawl_reason'], 'content_sha256': digest,
                             'snapshot_path': path})
        if len(tried) == len(order) and all(a.get('crawl_status') == 'not_found' for a in attempts):
            final_status, final_reason = 'not_found', 'all_hosts_not_found'
        elif len(tried) == len(order) and all(a.get('crawl_status') in ('not_found', 'parse_failed')
                                              for a in attempts):
            has_parse_failed = any(a.get('crawl_status') == 'parse_failed' for a in attempts)
            final_status = 'parse_failed' if has_parse_failed else 'not_found'
            final_reason = 'all_hosts_parse_failed' if has_parse_failed else 'all_hosts_not_found'
        else:
            final_status, final_reason = 'blocked', 'all_hosts_blocked_or_failed'
        return {'product_id': asin, 'crawl_status': final_status, 'crawl_reason': final_reason,
                'http_status': 0, 'final_url': None, 'locale_host': None, 'fetched_at': now(),
                'elapsed_ms': round((time.monotonic() - started) * 1000),
                'title': None, 'classification': 'uncertain', 'user_agent': args.user_agent,
                'attempts': attempts}

    counts = {'success': 0, 'not_found': 0, 'parse_failed': 0, 'blocked': 0, 'skipped': 0}
    processed = 0
    streak = {'blocked': 0}
    index = {'next': 0}
    index_lock = threading.Lock()
    write_lock = threading.Lock()

    def next_asin():
        with index_lock:
            if index['next'] >= len(pending):
                return None
            value = pending[index['next']]
            index['next'] += 1
            return value

    def write_progress(final=False):
        progress = {
            'updated_at': now(), 'final': final, 'target': len(target), 'already_done': len(done),
            'pending_at_start': len(pending), 'processed': processed, 'counts': counts,
            'hosts': {h: dict(s.stats, level=s.level_now()) for h, s in states.items()},
            'elapsed_seconds': round(time.monotonic() - started_wall, 1),
        }
        tmp = args.output_dir / 'progress.tmp'
        tmp.write_text(json.dumps(progress, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(args.output_dir / 'progress.json')

    with outcomes.open('a', encoding='utf-8', newline='\n') as out:
        def worker():
            nonlocal processed
            while True:
                asin = next_asin()
                if asin is None:
                    return
                if time.monotonic() >= deadline:
                    with write_lock:
                        counts['skipped'] += 1
                    continue
                if args.max_consecutive_blocked and streak['blocked'] >= args.max_consecutive_blocked:
                    return
                try:
                    record = work(asin)
                except Exception as exc:  # keep the crawl alive; one bad page must not stop the rest
                    record = {'product_id': asin, 'crawl_status': 'blocked',
                              'crawl_reason': f'worker_error:{type(exc).__name__}', 'fetched_at': now(),
                              'user_agent': args.user_agent}
                if record is None:
                    with write_lock:
                        counts['skipped'] += 1
                    continue
                with write_lock:
                    out.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
                    out.flush()
                    status = record.get('crawl_status', 'blocked')
                    counts[status] = counts.get(status, 0) + 1
                    processed += 1
                    if status == 'blocked':
                        streak['blocked'] += 1
                    elif status in ('success', 'not_found', 'parse_failed'):
                        streak['blocked'] = 0

        threads = [threading.Thread(target=worker, name=f'worker-{i}', daemon=True) for i in range(args.workers)]
        for thread in threads:
            thread.start()
        last_print = time.monotonic()
        while any(t.is_alive() for t in threads):
            time.sleep(2.0)
            if time.monotonic() - last_print >= 15:
                with write_lock:
                    write_progress()
                    snapshot = dict(counts)
                    done_now = processed
                ready = sum(1 for s in states.values() if s.ready_at() <= time.monotonic())
                print(f'processed={done_now} counts={snapshot} ready_hosts={ready}/{len(states)} at={now()}', flush=True)
                last_print = time.monotonic()
        for thread in threads:
            thread.join()
    write_progress(final=True)
    print(f'finished processed={processed} counts={counts} at={now()}', flush=True)


if __name__ == '__main__':
    main()
