"""Acquire missing product pages through the Jina Reader plugin channel (r.jina.ai).

The local egress IP is frequently challenged by Amazon's bot mitigation.  Jina
Reader fetches the target URL from its own infrastructure and returns the
extracted page as Markdown, so this channel does not consume the local IP's
Amazon quota.  Only marketplaces that were observed to return genuine product
pages through the reader are used by default (amazon.co.jp, amazon.com.au).

Every response body is stored gzip-compressed under its SHA-256; one JSON
outcome line is appended per finished product.  The run is resumable: products
already successful or confirmed absent are skipped on the next run.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
READER = 'https://r.jina.ai/'
DEFAULT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
DEFAULT_HOSTS = ('www.amazon.co.jp', 'www.amazon.com.au')
SOURCE_TABLES = (
    'sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
    'sup_review_parent_link', 'sup_page_product', 'sup_snap_2014_product',
    'sup_reader_product',
)
RULE_VERSION = 'reader-markdown-v1'
DIRECTIONAL = dict.fromkeys(map(ord, '\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'), None)
DETAIL_KEYS = {
    'director', 'directors', 'actors', 'actor', 'starring', 'studio', 'release date',
    'media format', 'run time', 'runtime', 'language', 'languages', 'subtitles', 'region',
    'region code', 'number of discs', 'producers', 'producer', 'format', 'edition', 'genre',
    'genres', 'mpaa rating', 'manufacturer', 'item weight', 'package dimensions',
}
ERROR_TITLES = ('service unavailable', 'server busy', 'lo sentimos', 'ci dispiace',
                'toutes nos excuses', 'er is iets misgegaan', 'sorry', 'error')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_target(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        existing = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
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


def save_snapshot(snapshot_dir: Path, body: bytes):
    digest = sha256_bytes(body)
    path = snapshot_dir / digest[:2] / (digest + '.md.gz')
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_bytes(gzip.compress(body, compresslevel=6))
        temp.replace(path)
    return digest, str(path)


def _clean(value: str) -> str:
    return re.sub(r'\s+', ' ', value.translate(DIRECTIONAL)).strip()


def parse_reader_markdown(text: str, target_asin: str, host: str, reader_url: str, target_url: str) -> dict:
    """Parse the Markdown returned by Jina Reader for an Amazon product page."""
    target_asin = target_asin.upper()
    result = {'crawl_status': 'parse_failed', 'crawl_reason': None, 'title': None,
              'classification': 'uncertain', 'details': {}, 'format': None,
              'evidence': {'rule_version': RULE_VERSION, 'target_asin': target_asin,
                           'source_host': host, 'reader_url': reader_url, 'target_url': target_url}}
    lines = text.splitlines()
    header_title = lines[0][6:].strip() if lines and lines[0].startswith('Title:') else ''
    result['evidence']['header_title'] = header_title
    low_head = header_title.lower()
    if 'page not found' in low_head or 'page not found' in text[:600].lower():
        result.update(crawl_status='not_found', crawl_reason='reader_page_not_found')
        return result
    marker = 'Markdown Content:'
    idx = text.find(marker)
    body = text[idx + len(marker):] if idx >= 0 else text
    body_lines = body.splitlines()
    candidates = []
    for i, line in enumerate(body_lines):
        if line.startswith('# ') and line[2:].strip():
            heading = _clean(line[2:])
            if '](http' in heading or len(heading) < 3:
                continue
            nxt = next((l.strip() for l in body_lines[i + 1:i + 4] if l.strip()), '')
            candidates.append((heading, nxt.startswith('Format:')))
    h1 = next((t for t, ok in candidates if ok), None) or (candidates[0][0] if candidates else None)
    title_source = 'markdown_h1'
    if not h1 and header_title:
        # Some layouts (e.g. "Brief content visible") have no Markdown heading.
        # The reader header carries the page <title>, such as
        # "Amazon.co.jp: The Transporter [DVD] : DVD" or
        # "My Dear Old Southern Home : Norman Blake & Nancy: Amazon.com.au: Movies & TV".
        candidate = re.sub(r'^Amazon\.[a-z.]+\s*:\s*', '', header_title).strip()
        candidate = candidate.split(' : ')[0].strip()
        if len(candidate) >= 3:
            h1 = candidate
            title_source = 'reader_page_title_header'
    if not h1 or len(text) < 3000:
        if any(token in low_head for token in ERROR_TITLES) or len(text) < 3000:
            result.update(crawl_status='blocked', crawl_reason='reader_error_page')
        return result
    result['evidence']['h1'] = h1
    result['evidence']['title_source'] = title_source
    # ASIN evidence: the detail bullets carry "ASIN : B000000DPS".
    asins = set(m.upper() for m in re.findall(r'ASIN\s*[^A-Za-z0-9\n]{0,8}([A-Z0-9]{10})\b', body))
    result['evidence']['asin_evidence'] = sorted(asins)
    if target_asin not in asins and title_source == 'reader_page_title_header':
        # No ASIN bullet in this layout; the evidence is the page <title> returned by the
        # reader for the requested /dp/<ASIN> URL (a missing ASIN yields "Page Not Found").
        result['evidence']['asin_evidence'] = ['requested_url_only']
        asins.add(target_asin)
    if target_asin not in asins:
        result['crawl_reason'] = 'missing_asin_evidence' if not asins else 'asin_mismatch'
        return result
    details = {}
    fmt = None
    for line in body_lines:
        clean = _clean(line)
        m = re.match(r'^\*\s+(.+?)\s*:\s*(.+)$', clean)
        if m:
            key = m.group(1).strip().lower()
            value = m.group(2).strip()
            if key in DETAIL_KEYS and value and key not in details:
                details[key] = value
            continue
        m = re.match(r'^Format:\s*(.+)$', clean)
        if m and fmt is None:
            fmt = m.group(1).strip()
    result['details'] = details
    result['format'] = fmt
    result['title'] = h1
    result['evidence']['details'] = details
    result['evidence']['format'] = fmt
    result['crawl_status'] = 'success'
    result['crawl_reason'] = 'reader_matching_asin_product_page'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'reports/page_acquisition_20261225/reader_pool')
    parser.add_argument('--hosts', default=','.join(DEFAULT_HOSTS))
    parser.add_argument('--interval', type=float, default=3.2,
                        help='Global seconds between reader requests (free tier allows 20/min).')
    parser.add_argument('--workers', type=int, default=1, help='Concurrent reader workers.')
    parser.add_argument('--time-budget', type=float, default=0.0)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--max-consecutive-blocked', type=int, default=20)
    parser.add_argument('--user-agent', default=DEFAULT_UA)
    parser.add_argument('--api-key', default='', help='Jina Reader API key (or set JINA_API_KEY).')
    parser.add_argument('--proxy', default=os.environ.get('ACQUIRE_PROXY', ''),
                        help='Optional HTTP(S) proxy URL, e.g. http://127.0.0.1:7897 (or set ACQUIRE_PROXY).')
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    outcomes = args.output_dir / 'outcomes.jsonl'
    snapshots = args.raw / 'reader_pages'
    snapshots.mkdir(parents=True, exist_ok=True)
    hosts = [h.strip() for h in args.hosts.split(',') if h.strip()]
    target = compute_target(args.db)
    done = load_done(outcomes)
    pending = [asin for asin in target if asin not in done]
    pending.sort(key=lambda a: (0 if a.startswith('B0') else 1,
                                hashlib.sha256(('reader|' + a).encode()).hexdigest()))
    if args.limit is not None:
        pending = pending[:args.limit]
    print(f'target={len(target)} already_done={len(done)} pending={len(pending)} hosts={hosts}', flush=True)
    if not pending:
        return

    api_key = args.api_key or os.environ.get('JINA_API_KEY', '')
    headers = {'User-Agent': args.user_agent, 'Accept': 'text/plain, text/markdown, */*'}
    if api_key:
        headers['Authorization'] = 'Bearer ' + api_key
    proxy = args.proxy.strip() or None
    proxy_map = {'http': proxy, 'https': proxy} if proxy else None
    print(f'proxy: {proxy or "direct"}', flush=True)
    started = time.monotonic()
    deadline = started + args.time_budget if args.time_budget > 0 else float('inf')
    counts = {'success': 0, 'not_found': 0, 'parse_failed': 0, 'blocked': 0}
    state = {'streak': 0, 'processed': 0, 'stop': False, 'next': 0}
    lock = threading.Lock()
    local = threading.local()

    class Pacer:
        """Global spacing between reader requests shared by all workers."""

        def __init__(self, interval: float):
            self.interval = interval
            self.lock = threading.Lock()
            self.next_slot = time.monotonic()

        def wait(self):
            while True:
                with self.lock:
                    current = time.monotonic()
                    slot = max(self.next_slot, current)
                    if slot - current <= 0.05:
                        self.next_slot = slot + self.interval
                        return
                time.sleep(min(slot - current, 0.25))

        def delay(self, seconds: float):
            with self.lock:
                self.next_slot = max(self.next_slot, time.monotonic() + seconds)

    pacer = Pacer(args.interval)

    def session():
        value = getattr(local, 'session', None)
        if value is None:
            value = requests.Session()
            value.headers.update(headers)
            if proxy_map:
                value.proxies.update(proxy_map)
            local.session = value
        return value

    def write_progress(final=False):
        with lock:
            snapshot = {'processed': state['processed'], 'counts': dict(counts)}
        data = {'updated_at': now(), 'final': final, 'target': len(target), 'already_done': len(done),
                'pending_at_start': len(pending), 'processed': snapshot['processed'], 'counts': snapshot['counts'],
                'elapsed_seconds': round(time.monotonic() - started, 1), 'hosts': hosts}
        tmp = args.output_dir / 'progress.tmp'
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(args.output_dir / 'progress.json')

    def work(asin: str):
        attempts = []
        record = None
        for host in hosts:
            if state['stop'] or time.monotonic() >= deadline:
                break
            pacer.wait()
            target_url = f'https://{host}/dp/{asin}'
            reader_url = READER + target_url
            t0 = time.monotonic()
            try:
                response = session().get(reader_url, timeout=90)
            except requests.RequestException as exc:
                attempts.append({'host': host, 'status': 0, 'crawl_status': 'blocked',
                                 'reason': type(exc).__name__})
                pacer.delay(2.0)
                continue
            elapsed_ms = round((time.monotonic() - t0) * 1000)
            if response.status_code in (401, 429, 451):
                attempts.append({'host': host, 'status': response.status_code, 'crawl_status': 'blocked',
                                 'reason': f'reader_http_{response.status_code}'})
                pacer.delay(10.0)
                continue
            if response.status_code >= 500:
                attempts.append({'host': host, 'status': response.status_code, 'crawl_status': 'blocked',
                                 'reason': f'reader_http_{response.status_code}'})
                pacer.delay(5.0)
                continue
            body_bytes = response.content
            text = body_bytes.decode('utf-8', errors='replace')
            parsed = parse_reader_markdown(text, asin, host, reader_url, target_url)
            status = parsed['crawl_status']
            if status == 'success':
                digest, path = save_snapshot(snapshots, body_bytes)
                record = {'product_id': asin, 'crawl_status': 'success', 'crawl_reason': parsed['crawl_reason'],
                          'http_status': response.status_code, 'final_url': target_url,
                          'reader_url': reader_url, 'locale_host': host, 'fetched_at': now(),
                          'elapsed_ms': elapsed_ms, 'content_sha256': digest, 'snapshot_path': path,
                          'title': parsed.get('title'), 'classification': parsed.get('classification'),
                          'user_agent': args.user_agent, 'parsed': parsed, 'attempts': attempts}
                break
            if status == 'not_found':
                attempts.append({'host': host, 'status': response.status_code, 'crawl_status': 'not_found',
                                 'reason': parsed['crawl_reason'], 'elapsed_ms': elapsed_ms})
                continue
            attempts.append({'host': host, 'status': response.status_code, 'crawl_status': status,
                             'reason': parsed['crawl_reason'], 'elapsed_ms': elapsed_ms})
        if record is None:
            statuses = [a.get('crawl_status') for a in attempts]
            if len(attempts) == len(hosts) and statuses and all(s == 'not_found' for s in statuses):
                final_status, final_reason = 'not_found', 'reader_all_hosts_not_found'
            elif len(attempts) == len(hosts) and statuses and all(s in ('not_found', 'parse_failed') for s in statuses):
                final_status, final_reason = 'parse_failed', 'reader_all_hosts_unusable'
            else:
                final_status, final_reason = 'blocked', 'reader_all_hosts_blocked_or_failed'
            record = {'product_id': asin, 'crawl_status': final_status, 'crawl_reason': final_reason,
                      'http_status': 0, 'final_url': None, 'locale_host': None, 'fetched_at': now(),
                      'title': None, 'classification': 'uncertain', 'user_agent': args.user_agent,
                      'attempts': attempts}
        return record

    with outcomes.open('a', encoding='utf-8', newline='\n') as out:
        def runner():
            while True:
                if state['stop'] or time.monotonic() >= deadline:
                    return
                with lock:
                    if state['next'] >= len(pending):
                        return
                    asin = pending[state['next']]
                    state['next'] += 1
                record = work(asin)
                with lock:
                    out.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
                    out.flush()
                    state['processed'] += 1
                    counts[record['crawl_status']] = counts.get(record['crawl_status'], 0) + 1
                    if record['crawl_status'] == 'blocked':
                        state['streak'] += 1
                    else:
                        state['streak'] = 0
                    if args.max_consecutive_blocked and state['streak'] >= args.max_consecutive_blocked:
                        state['stop'] = True
                    done_now = state['processed']
                    snapshot = dict(counts)
                if done_now % 20 == 0:
                    write_progress()
                    print(f'processed={done_now} counts={snapshot} at={now()}', flush=True)

        threads = [threading.Thread(target=runner, name=f'reader-{i}', daemon=True) for i in range(args.workers)]
        for thread in threads:
            thread.start()
        last_print = time.monotonic()
        while any(thread.is_alive() for thread in threads):
            time.sleep(2.0)
            if time.monotonic() - last_print >= 10:
                write_progress()
                with lock:
                    print(f'processed={state["processed"]} counts={dict(counts)} at={now()}', flush=True)
                last_print = time.monotonic()
        for thread in threads:
            thread.join()
    write_progress(final=True)
    print(f'finished processed={state["processed"]} counts={counts} at={now()}', flush=True)


if __name__ == '__main__':
    main()
