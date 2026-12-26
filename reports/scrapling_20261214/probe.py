"""Perform one robots-authorized, non-impersonating product request."""
import csv
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

os.environ['SCRAPLING_INTERNAL_REQUESTS'] = '0'
from scrapling.fetchers import Fetcher

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
UA = 'AmazonMovieETL/1.0 (+https://github.com/Keith-hq/amazon-movie-etl-entity-lineage)'
ROBOTS = 'https://www.amazon.com/robots.txt'


def now():
    return datetime.now(timezone.utc).isoformat()


def main():
    summary = {'started_at': now(), 'robots_requests': 0, 'product_fetch_calls': 0,
               'network_requests_observed': 0, 'product_responses': 0,
               'user_agent': UA, 'single_concurrency': True, 'minimum_delay_seconds': 5,
               'impersonate': None, 'stealthy_headers': False, 'follow_redirects': False,
               'retries': 1, 'outcomes': []}
    try:
        with (ROOT / 'reports/closure_20261107/production/acquisition/all_products.csv').open(encoding='utf-8-sig', newline='') as source:
            row = next(item for item in csv.DictReader(source) if item['crawl_status'] == 'not_collected')
        asin = row['product_id']
        url = f'https://www.amazon.com/dp/{asin}'
        summary['target_asin'] = asin
        summary['robots_requests'] = 1
        start = time.monotonic()
        with urlopen(Request(ROBOTS, headers={'User-Agent': UA}), timeout=30) as response:
            robots_body = response.read()
            (OUT / 'robots.txt').write_bytes(robots_body)
            summary['robots'] = {'status': response.status, 'url': response.url,
                                 'sha256': hashlib.sha256(robots_body).hexdigest(),
                                 'headers': dict(response.headers), 'observed_at': now()}
            summary['network_requests_observed'] += 1
            if response.status != 200 or response.url != ROBOTS:
                summary['stop_reason'] = 'robots_unavailable_or_redirected'
                return
        parser = RobotFileParser()
        parser.parse(robots_body.decode('utf-8', 'replace').splitlines())
        allowed = parser.can_fetch(UA, url)
        summary['robots']['target_allowed'] = allowed
        if not allowed:
            summary['stop_reason'] = 'robots_disallowed'
            return
        time.sleep(max(0, 5 - (time.monotonic() - start)))
        summary['product_fetch_calls'] = 1
        summary['product_request_started_at'] = now()
        response = Fetcher.get(url, headers={'User-Agent': UA}, impersonate=None,
                               stealthy_headers=False, follow_redirects=False,
                               retries=1, timeout=30)
        summary['product_responses'] = 1
        summary['network_requests_observed'] += 1
        body = response.body
        (OUT / 'product_response.html').write_bytes(body)
        decoded = body.decode('utf-8', 'replace').lower()
        markers = ['validatecaptcha', 'robot check', 'enter the characters you see',
                   'not a robot', 'automated access to amazon',
                   'sorry, we just need to make sure']
        matches = [marker for marker in markers if marker in decoded]
        status = response.status
        if status in (401, 403, 407, 429, 503) or matches:
            state = 'blocked'
            reason = 'verification_page' if matches else f'http_{status}'
        elif status in (404, 410):
            state, reason = 'not_found', f'http_{status}'
        elif 300 <= status < 400:
            state, reason = 'not_collected', 'redirect_not_followed'
        else:
            state, reason = 'unverified', 'requires_product_asin_and_content_validation'
        summary['outcomes'].append({'asin': asin, 'url': url, 'final_url': str(response.url),
                                    'status': status, 'state': state, 'reason': reason,
                                    'verification_markers': matches,
                                    'body_sha256': hashlib.sha256(body).hexdigest(),
                                    'body_bytes': len(body), 'snapshot': 'product_response.html',
                                    'headers': dict(response.headers), 'observed_at': now()})
        summary['stop_reason'] = reason if state == 'blocked' else 'single_product_probe_complete'
    except Exception as error:
        summary['stop_reason'] = 'error'
        summary['error'] = f'{type(error).__name__}: {error}'
    finally:
        summary['finished_at'] = now()
        (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
