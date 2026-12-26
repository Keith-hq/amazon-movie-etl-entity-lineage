"""Account for every product without representing deferred work as HTTP attempts."""
from __future__ import annotations

import csv
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

from .crawler import _connect, _now, ASIN_RE
from .quality import write_json


def close_inventory(db_path, snapshot_dir, output, limit=100):
    """Probe in small batches; stop after three consecutive unusable pages.

    A domain circuit breaker defers requests, it does not establish the status
    of unrequested pages. Such products retain not_collected and a policy row
    with network_attempt=0 and no HTTP status or product-page snapshot.
    """
    if not 1 <= limit <= 100:
        raise ValueError('Network budget must be between 1 and 100 products')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = _now()
    archive = output/'evidence'
    archive.mkdir(exist_ok=True)
    previous = output/'run_evidence.json'
    if previous.exists():
        data=previous.read_bytes()
        immutable=archive/(hashlib.sha256(data).hexdigest()+'.json')
        if not immutable.exists():immutable.write_bytes(data)
    probes, selected = [], 0
    reason = 'run_network_budget_exhausted'
    while selected < limit:
        with closing(sqlite3.connect(db_path)) as con:
            remaining = con.execute("SELECT count(*) FROM product WHERE crawl_status='not_collected'").fetchone()[0]
        if not remaining:
            reason = 'inventory_already_attempted'
            break
        size = min(3, limit-selected, remaining)
        log = output / f'probe-{len(probes)+1:03d}.log'
        with log.open('w', encoding='utf8') as stream:
            run = subprocess.run([sys.executable, '-m', 'amazon_etl', 'crawl',
                '--db', str(db_path), '--snapshots', str(snapshot_dir), '--limit', str(size)],
                stdout=stream, stderr=subprocess.STDOUT, check=False)
        if run.returncode:
            raise RuntimeError(f'Crawler failed: {log}')
        content = log.read_text(encoding='utf8')
        start = content.rfind('\n{')
        result = json.loads(content[start+1:]) if start >= 0 else json.loads(content)
        if 'selected_products' not in result:
            result = None
        if result is None:
            raise RuntimeError(f'Crawler result absent: {log}')
        selected += result['selected_products']
        with closing(sqlite3.connect(db_path)) as con:
            statuses = list(con.execute('SELECT product_id,crawl_status,crawl_reason FROM product WHERE product_id IN '
                '(SELECT product_id FROM crawl_attempt WHERE session_id=? AND product_id IS NOT NULL)',
                (result['session_id'],)))
        probes.append(dict(result=result, log=str(log), product_outcomes=statuses))
        # An unavailable robots file or transport failure must stop this run too.
        # A 404 is a usable response and does not trip the domain circuit breaker.
        if statuses and len(statuses) >= size and all(x[1] in ('blocked','timeout','parse_failed') for x in statuses):
            reason = 'domain_circuit_open_after_three_unusable_products'
            break
        if result['selected_products'] == 0:
            break
    evidence = dict(started_at=started, finished_at=_now(), reason=reason,
        probes=probes, network_product_budget=limit,
        interpretation='Shared run deferral evidence only; does not prove unrequested pages inaccessible.')
    evidence_path = output/'run_evidence.json'
    write_json(evidence_path, evidence)
    evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    (archive/(evidence_hash+'.json')).write_bytes(evidence_path.read_bytes())
    session = 'inventory-policy:' + str(uuid.uuid4())
    now = _now()
    con = _connect(db_path)
    deferred = list(con.execute("SELECT product_id FROM product WHERE crawl_status='not_collected' ORDER BY product_id"))
    values = []
    for (asin,) in deferred:
        url = 'https://www.amazon.com/dp/' + asin
        why = reason if ASIN_RE.fullmatch(asin) else 'invalid_asin'
        values.append((str(uuid.uuid4()), session, asin, url, url,
            hashlib.sha256(url.encode()).hexdigest(), now, now,
            why + '; evidence_sha256=' + evidence_hash))
    with con:
        con.executemany('''INSERT INTO crawl_attempt(attempt_id,session_id,product_id,source_type,
            original_url,request_url,url_sha256,started_at,finished_at,crawl_status,reason,
            network_attempt,rule_version) VALUES(?,?,?,'policy',?,?,?,?,?,'not_collected',?,0,'inventory-policy-v1')''', values)
        con.executemany("UPDATE product SET crawl_reason=? WHERE product_id=? AND crawl_status='not_collected'",
            [(v[-1],v[2]) for v in values])
    query = '''SELECT p.product_id,p.crawl_status,p.crawl_reason,p.classification,
        (SELECT count(*) FROM crawl_attempt a WHERE a.product_id=p.product_id AND a.network_attempt=1) network_attempts,
        (SELECT count(*) FROM crawl_attempt a WHERE a.product_id=p.product_id AND a.source_type='offline') offline_attempts,
        (SELECT count(*) FROM crawl_attempt a WHERE a.product_id=p.product_id AND a.source_type='policy') policy_events
        FROM product p ORDER BY p.product_id'''
    path = output/'all_products.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['product_id','crawl_status','reason','classification','network_attempts','offline_attempts','policy_events'])
        writer.writerows(con.execute(query))
    distribution = dict(con.execute('SELECT crawl_status,count(*) FROM product GROUP BY crawl_status'))
    total = con.execute('SELECT count(*) FROM product').fetchone()[0]
    missing = con.execute("SELECT count(*) FROM product WHERE crawl_status IS NULL OR (crawl_status <> 'success' AND coalesce(crawl_reason,'')='')").fetchone()[0]
    con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    con.close()
    result = dict(generated_at=_now(), db=str(Path(db_path).resolve()), inventory_products=total,
        all_inventory_accounted_for=missing==0 and sum(distribution.values())==total,
        missing_failure_reasons=missing, status_distribution=distribution,
        deferred_products=len(deferred), requested_products_this_run=selected,
        domain_stop_reason=reason, per_product_manifest=str(path),
        per_product_manifest_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        evidence=str(evidence_path), evidence_sha256=evidence_hash,
        all_product_pages_requested=not deferred,
        scope='Full inventory disposition, bounded real HTTP acquisition; deferred rows are not HTTP attempts.')
    write_json(output/'summary.json',result)
    return result
