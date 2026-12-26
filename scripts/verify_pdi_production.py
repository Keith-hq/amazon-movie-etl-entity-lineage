"""PDI's final read-only gate, preserving the full integrity report from T12."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'scripts'))
from amazon_etl.__main__ import demo
from amazon_etl.entities import audit_entities
from amazon_etl.coverage import coverage
from amazon_etl.quality import write_json, export_products
from finalize_production import run_queries
from verify_raw_roundtrip import verify
from verify_production_examples import verify as verify_examples


def run(db, reports, source_audit):
    db, reports = Path(db).resolve(), Path(reports).resolve()
    quality_path = reports/'quality.json'
    quality = json.loads(quality_path.read_text(encoding='utf8'))
    if not quality.get('raw_review_release_ready') or Path(quality['db']).resolve()!=db:
        raise ValueError('T12 full-corpus quality report absent or failed')
    if db.stat().st_mtime > datetime.fromisoformat(quality['generated_at']).timestamp():
        raise ValueError('Warehouse changed after the full T12 quality gate')
    audit_hash = hashlib.sha256(Path(source_audit).read_bytes()).hexdigest()
    if audit_hash != quality['independent_source_audit']['sha256']:
        raise ValueError('Source census changed after T12')
    checks={}
    for name, call in [('raw_roundtrip',lambda:verify(db)),('entity_audit',lambda:audit_entities(db)),
                       ('coverage',lambda:coverage(db)),('queries',lambda:run_queries(db)),
                       ('production_examples',lambda:verify_examples(db,reports/'production_examples.json')),
                       ('offline',lambda:demo(reports/'offline')),('export',lambda:export_products(db,reports))]:
        print(json.dumps(dict(stage=name,status='running')),flush=True)
        result=call()
        write_json(reports/(name+'.json'),result)
        if name in ('raw_roundtrip','entity_audit','queries','production_examples') and not result.get('passed'):
            raise ValueError(name+' failed')
        if name=='offline' and not (result['idempotent'] and result['recovery_record_accounting']
                and result['quality_checks_passed'] and result['entity_lineage_audit']['passed']):
            raise ValueError('Offline recovery or lineage acceptance failed')
        checks[name]=True
        print(json.dumps(dict(stage=name,status='complete')),flush=True)
    result=dict(passed=True,generated_at=datetime.now(timezone.utc).isoformat(),db=str(db),
        db_mtime_ns=db.stat().st_mtime_ns,raw_roundtrip=True,raw_quality=True,
        entity_structure=True,queries=True,checks=checks,entity_human_approved=False,
        execution='PDI J00 / T12 full integrity + J03 independent read-only verification',
        report_sha256={name:hashlib.sha256((reports/(name+'.json')).read_bytes()).hexdigest()
                       for name in ('quality','raw_roundtrip','entity_audit','queries')},
        scope='Full-corpus structural acceptance; matching accuracy reported separately on reviewed samples.')
    write_json(reports/'verification.json',result)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);p.add_argument('--reports',required=True);p.add_argument('--source-audit',required=True)
    a=p.parse_args();print(json.dumps(run(a.db,a.reports,a.source_audit),ensure_ascii=False))
