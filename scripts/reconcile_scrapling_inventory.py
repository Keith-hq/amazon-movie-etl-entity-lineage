"""Reconcile the recorded Scrapling probe into a new product-status inventory."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'reports/closure_20261107/production/acquisition'
PROBE = ROOT / 'reports/scrapling_20261214'
OUTPUT = ROOT / 'reports/acquisition_20261214'
EXTRA_FIELDS = ['previous_reason', 'latest_http_status', 'latest_final_url',
                'latest_observed_at', 'latest_snapshot', 'latest_snapshot_sha256',
                'latest_evidence']


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main() -> None:
    baseline_path = BASE / 'all_products.csv'
    baseline_summary = json.loads((BASE / 'summary.json').read_text(encoding='utf-8-sig'))
    probe_path = PROBE / 'summary.json'
    probe = json.loads(probe_path.read_text(encoding='utf-8-sig'))
    baseline_hash = sha256(baseline_path)
    if baseline_hash != baseline_summary['per_product_manifest_sha256']:
        raise ValueError('Baseline inventory does not match its recorded hash')
    if probe['product_fetch_calls'] != 1 or probe['product_responses'] != 1 or len(probe['outcomes']) != 1:
        raise ValueError('Expected one recorded product response')
    outcome = probe['outcomes'][0]
    if outcome['asin'] != probe['target_asin'] or outcome['state'] != 'blocked' or outcome['reason'] != 'verification_page':
        raise ValueError('Probe does not record the expected verification-page block')
    snapshot = (PROBE / outcome['snapshot']).resolve()
    if snapshot.parent != PROBE.resolve() or sha256(snapshot) != outcome['body_sha256'] or snapshot.stat().st_size != outcome['body_bytes']:
        raise ValueError('Probe response snapshot does not match its recorded identity')
    body = snapshot.read_bytes().lower()
    if b'validatecaptcha' not in body or b'automated access to amazon' not in body:
        raise ValueError('Expected verification-page markers are absent')

    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / 'all_products.csv'
    summary_path = OUTPUT / 'summary.json'
    if target.exists() or summary_path.exists():
        raise FileExistsError('Output already exists; preserve it and choose a new run directory')
    original_counts, current_counts = Counter(), Counter()
    seen = set()
    changed = []
    with baseline_path.open('r', encoding='utf-8-sig', newline='') as source, target.open('x', encoding='utf-8', newline='') as destination:
        reader = csv.DictReader(source)
        original_fields = ['product_id', 'crawl_status', 'reason', 'classification',
                           'network_attempts', 'offline_attempts', 'policy_events']
        if reader.fieldnames != original_fields:
            raise ValueError('Unexpected baseline CSV fields')
        writer = csv.DictWriter(destination, fieldnames=original_fields + EXTRA_FIELDS)
        writer.writeheader()
        for row in reader:
            product_id = row['product_id']
            if product_id in seen:
                raise ValueError('Duplicate product ID in baseline: ' + product_id)
            seen.add(product_id)
            original_counts[row['crawl_status']] += 1
            if product_id == outcome['asin']:
                if row['crawl_status'] != 'not_collected' or row['network_attempts'] != '0':
                    raise ValueError('The recorded probe no longer applies to this baseline row')
                row['previous_reason'] = row['reason']
                row['crawl_status'] = 'blocked'
                row['reason'] = 'verification_or_robot_page'
                row['network_attempts'] = '1'
                row['latest_http_status'] = str(outcome['status'])
                row['latest_final_url'] = outcome['final_url']
                row['latest_observed_at'] = outcome['observed_at']
                row['latest_snapshot'] = snapshot.relative_to(ROOT).as_posix()
                row['latest_snapshot_sha256'] = outcome['body_sha256']
                row['latest_evidence'] = probe_path.relative_to(ROOT).as_posix()
                changed.append(product_id)
            current_counts[row['crawl_status']] += 1
            writer.writerow(row)
    if (len(seen) != baseline_summary['inventory_products'] or
            dict(original_counts) != baseline_summary['status_distribution'] or
            changed != [outcome['asin']] or sum(current_counts.values()) != len(seen)):
        raise ValueError('Inventory counts or changed rows do not reconcile')
    expected_counts = original_counts.copy()
    expected_counts['not_collected'] -= 1
    expected_counts['blocked'] += 1
    if current_counts != expected_counts:
        raise ValueError('Unexpected status distribution change')
    summary = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'inventory_products': len(seen),
        'baseline_manifest': str(baseline_path),
        'baseline_manifest_sha256': baseline_hash,
        'baseline_status_distribution': dict(original_counts),
        'output_manifest': str(target),
        'output_manifest_sha256': sha256(target),
        'status_distribution': dict(current_counts),
        'updated_product_ids': changed,
        'new_product_requests': probe['product_fetch_calls'],
        'new_product_responses': probe['product_responses'],
        'probe_evidence': str(probe_path),
        'probe_evidence_sha256': sha256(probe_path),
        'new_response_snapshot': str(snapshot),
        'new_response_sha256': outcome['body_sha256'],
        'scope': 'A derived inventory with one actual 2026-12-14 response. Unrequested records remain not_collected.',
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
