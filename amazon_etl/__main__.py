"""Single entry point for local execution and PDI job steps."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent


def emit(value):
    print(json.dumps(value,ensure_ascii=False,indent=2,default=str),flush=True)


def init(db_path):
    from .ingest import connect, initialize
    db = connect(db_path)
    initialize(db)
    db.executescript((ROOT/"sql/entity_schema.sql").read_text(encoding="utf-8"))
    from .crawler import ensure_crawl_schema
    ensure_crawl_schema(db)
    db.close()
    from .metadata import SCHEMA as metadata_schema
    from .entities import connection as entity_connection
    with entity_connection(db_path) as db:
        db.executescript(metadata_schema)
    return {"status":"initialized","db":str(db_path)}


def demo(output):
    """Isolated synthetic acceptance run, with restart and idempotence evidence."""
    from .ingest import ingest, connect
    from .entities import integrate, query_lineage, impact, audit_entities
    from .quality import quality, write_json
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    # A new execution never overwrites an earlier demonstration or production DB.
    folder=output/("demo_"+uuid.uuid4().hex[:10])
    folder.mkdir()
    source=folder/"reviews.txt.gz"
    products=sorted({json.loads(line)["product_id"] for line in (ROOT/"data/fixtures/entities.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()})
    with gzip.open(source,"wb") as stream:
        for i,asin in enumerate(products):
            block=(f"product/productId: {asin}\nreview/userId: TESTUSER{i:04d}\nreview/profileName: Synthetic reviewer\n"
                   "review/helpfulness: 0/0\nreview/score: 4.0\nreview/time: 1000000000\n"
                   "review/summary: SYNTHETIC ACCEPTANCE FIXTURE\nreview/text: Never use this fixture as production evidence.\n\n").encode()
            stream.write(block)
            if i==0:stream.write(block)
    db=folder/"demo.sqlite"
    interrupted=ingest(source,db,batch_size=3,stop_after_batches=1)
    resumed=ingest(source,db,batch_size=3)
    repeat=ingest(source,db,batch_size=3)
    init(db)
    first=integrate(db,ROOT/"data/fixtures/entities.jsonl")
    tables=["review","product","logical_review","review_mapping","movie","person","product_movie","movie_person","field_assertion","assertion_edge","field_selection","merge_decision"]
    def counts():
        con=connect(db)
        try:return {t:con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        finally:con.close()
    before=counts()
    second=integrate(db,ROOT/"data/fixtures/entities.jsonl")
    after=counts()
    con=connect(db)
    movie=con.execute("SELECT movie_id FROM movie WHERE title IS NOT NULL ORDER BY movie_id LIMIT 1").fetchone()
    src=con.execute("SELECT source_record_id FROM source_record ORDER BY source_record_id LIMIT 1").fetchone()
    con.close()
    expected={"reviews":len(products)+1,"products":len(products),"users":len(products)}
    audited=quality(db,folder/"quality.json",expected=expected)
    result={"scope":"synthetic_fixture_only","db":str(db.resolve()),"interrupted":interrupted,"resumed":resumed,
            "repeat":repeat,"entity_first":first,"entity_repeat":second,"counts_before":before,"counts_after":after,
            "idempotent":before==after,"recovery_record_accounting":audited["counts"]["reviews"]==len(products)+1,
            "lineage":query_lineage(db,"movie",movie[0],"title") if movie else None,
            "source_impact":impact(db,src[0]) if src else [],"quality_checks_passed":all(c["passed"] for c in audited["checks"]),
            "entity_lineage_audit":audit_entities(db,allow_synthetic=True),
            "note":"Software acceptance on synthetic fixtures does not certify real entity matching or full corpus counts."}
    write_json(folder/"acceptance.json",result)
    write_json(output/"latest_demo.json",result)
    if not (result["idempotent"] and result["recovery_record_accounting"] and result["quality_checks_passed"]):
        raise ValueError("Offline acceptance failed; inspect acceptance.json")
    return result


def run(config_path):
    from .download import download
    from .ingest import ingest
    from .metadata import import_ucsd
    from .entities import finalize_ucsd_feed
    from .source_audit import audit_source
    from .quality import quality,export_products,write_json
    config=json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    report_dir=Path(config["reports"])
    report_dir.mkdir(parents=True,exist_ok=True)
    run_id=uuid.uuid4().hex
    def stage(name, callback):
        start=time.monotonic()
        emit({"stage":name,"status":"running","run_id":run_id})
        result=callback()
        write_json(report_dir/(name+".json"),result)
        emit({"stage":name,"status":"completed","elapsed_s":round(time.monotonic()-start,2)})
        return result
    stage("download",lambda:download(config["source_url"],config["source"],workers=8))
    audit_path = Path(config.get("source_audit", report_dir/"source_audit.json"))
    census = stage("source_audit",lambda:audit_source(config["source"],audit_path))
    if not census["certification_ready"]:
        raise ValueError("Independent source census failed; production pipeline stopped")
    ingestion = stage("ingest",lambda:ingest(config["source"],config["db"]))
    if ingestion["status"] not in ("complete","noop") or ingestion["record_count"] != census["counts"]["reviews"]:
        raise ValueError("Imported record total differs from the independent full source census")
    init(config["db"])
    if config.get("ucsd_source") and Path(config["ucsd_source"]).exists():
        metadata = stage("metadata",lambda:import_ucsd(config["ucsd_source"],config["db"],config["metadata"]))
        integration = stage("integrate",lambda:integrate_batches(config["db"],config["metadata"],config.get("rule_version","1.0.0")))
        if integration["quarantined_count"] != 0:
            raise ValueError("Metadata integration quarantined rows; source feed was not synchronized")
        stage("metadata_feed_sync",lambda:finalize_ucsd_feed(config["db"],metadata["file_sha256"],config.get("rule_version","1.0.0")))
    report=stage("quality",lambda:quality(config["db"],report_dir/"quality.json",full_integrity=True,source_audit=audit_path))
    if not report["raw_review_release_ready"]:
        raise ValueError("Production quality gate failed; data must not be published")
    stage("export",lambda:export_products(config["db"],report_dir))
    return {"run_id":run_id,"raw_review_ready":True,"integrated_entity_status":"pending_human_evaluation"}


def integrate_batches(db_path,input_path,rule_version="1.0.0",batch_size=1000):
    """Bound per-transaction integration memory and preserve exact batch evidence."""
    from .entities import integrate
    from .download import sha256_file
    from .quality import write_json
    input_path=Path(input_path)
    folder=input_path.parent/(input_path.stem+".batches."+sha256_file(input_path)[:12])
    folder.mkdir(exist_ok=True)
    counts={"inserted_count":0,"updated_count":0,"quarantined_count":0,"merged_count":0}
    results=[]
    batch=[]
    processed_records=0
    def flush():
        nonlocal processed_records
        path=folder/f"{len(results):05d}.jsonl"
        content="".join(batch)
        if path.exists() and path.read_text(encoding="utf-8")!=content:
            raise ValueError("Immutable batch contents changed")
        if not path.exists():path.write_text(content,encoding="utf-8",newline="\n")
        result=integrate(db_path,path,rule_version)
        results.append(result)
        processed_records+=len(batch)
        for key in counts:counts[key]+=result[key]
        emit({"event":"integration_progress","batches":len(results),"records":processed_records,**counts})
        batch.clear()
    with input_path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():batch.append(line if line.endswith("\n") else line+"\n")
            if len(batch)>=batch_size:flush()
    if batch:flush()
    result={"status":"completed","input":str(input_path),"records":processed_records,"batches":len(results),"batch_results":results,**counts}
    write_json(folder/"manifest.json",result)
    return result


def stage_command(args):
    """Logical PDI stages share the same tested, consolidated implementations."""
    from .ingest import ingest
    from .quality import quality, export_products
    from .entities import integrate
    from .crawler import export_page_metadata
    init(args.db)
    if args.name=="T01":return ingest(args.source,args.db)
    if args.name=="T02":return export_products(args.db,args.output)
    if args.name=="T03":
        path=Path(args.output)/"live_metadata.jsonl"
        path.parent.mkdir(parents=True,exist_ok=True)
        return export_page_metadata(args.db,path)
    if args.name in ("T04","T05","T06","T07","T08","T09","T11"):
        # Atomic integration implements classification, matching, resolution and lineage
        # together. Replays are idempotent; no uncommitted intermediate state leaks.
        inputs=list(dict.fromkeys(str(p) for p in [Path(args.input) if args.input else Path(args.output)/"live_metadata.jsonl",Path(args.output)/"live_metadata.jsonl"] if p.exists()))
        if not inputs:
            raise ValueError("Metadata input missing; PDI must not silently skip integration")
        import hashlib
        from .quality import write_json
        # These logical stages share ONE atomic implementation. Reuse only a
        # successful receipt bound to exact inputs, matcher bytes and unchanged
        # database, rather than reapplying the same 100k records seven times.
        identity={"db":str(Path(args.db).resolve()),
            "inputs":{str(Path(p).resolve()):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in inputs},
            "matcher_sha256":hashlib.sha256(Path(__file__).with_name('entities.py').read_bytes()).hexdigest()}
        def database_state():
            paths=[Path(args.db),Path(str(args.db)+'-wal')]
            return {str(p):([p.stat().st_size,p.stat().st_mtime_ns] if p.exists() else None) for p in paths}
        receipt=Path(args.output)/'atomic_integration_receipt.json'
        if receipt.exists():
            previous=json.loads(receipt.read_text(encoding='utf8'))
            if (previous.get('identity')==identity and previous.get('passed') is True
                    and previous.get('database_state')==database_state()):
                return {"status":"verified_predecessor_atomic_integration","stage":args.name,
                    "completed_by":previous['completed_by'],"receipt":str(receipt),"identity":identity}
        result={"batches":[integrate_batches(args.db,path) for path in inputs]}
        if any(r['quarantined_count'] for r in result['batches']):
            raise ValueError('Atomic integration quarantined records')
        write_json(receipt,{"passed":True,"identity":identity,"completed_by":args.name,
            "db_mtime_ns":Path(args.db).stat().st_mtime_ns,"database_state":database_state(),"result":result})
        return result
    if args.name=="T10":
        return {"status":"implemented_transactionally_in_T01","dedup_rule":"exact-all-eight-raw-fields-v1"}
    if args.name=="T12":
        from .source_audit import audit_source
        import sqlite3
        checkpoint=sqlite3.connect(args.db,timeout=60)
        try:
            busy,_,_=checkpoint.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if busy:raise ValueError('Cannot checkpoint a busy warehouse before acceptance')
        finally:checkpoint.close()
        audit_path=Path(args.source_audit) if args.source_audit else Path(args.output)/"source_audit.json"
        census=audit_source(args.source,audit_path)
        if not census["certification_ready"]:
            raise ValueError("Independent source census failed; T12 will not certify the warehouse")
        report=quality(args.db,Path(args.output)/"quality.json",full_integrity=True,
                       source_audit=audit_path)
        if not report["raw_review_release_ready"]:raise ValueError("Full corpus quality gate failed")
        return report
    raise ValueError("Unknown logical stage")


def main(argv=None):
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="command",required=True)
    for name in ("init","ingest","crawl","crawl-inventory","integrate","quality","export","release","lineage","impact","product","person","evaluate","verify","stage","metadata","source-audit"):
        p=subs.add_parser(name)
        if name not in ("evaluate", "source-audit"):p.add_argument("--db",required=True)
        if name=="evaluate":p.add_argument("--minimum-pairs",type=int,default=100)
        if name in ("ingest","stage","metadata","source-audit"):p.add_argument("--source",required=True)
        if name in ("integrate","evaluate","stage"):p.add_argument("--input",required=name!="stage")
        if name in ("quality","export","release","verify","stage","metadata","source-audit","crawl-inventory"):p.add_argument("--output",required=True)
        if name in ("crawl","stage","crawl-inventory"):p.add_argument("--snapshots",required=name in ("crawl","crawl-inventory"))
        if name in ("crawl","crawl-inventory"):
            p.add_argument("--limit",type=int,default=100);p.add_argument("--delay",type=float,default=5)
        if name=="quality":p.add_argument("--require-full",action="store_true")
        if name in ("quality","release","verify","stage"):p.add_argument("--source-audit")
        if name=="integrate":p.add_argument("--rule-version",default="1.0.0")
        if name=="lineage":
            p.add_argument("--entity-type",choices=["movie","person","product"],required=True)
            p.add_argument("--entity-id",required=True);p.add_argument("--field",required=True)
        if name=="impact":p.add_argument("--source-id",required=True)
        if name=="product":p.add_argument("--product-id",required=True)
        if name=="person":p.add_argument("--person-id",required=True)
        if name=="evaluate":p.add_argument("--entity-type",choices=["movie","person"],required=True)
        if name=="stage":p.add_argument("--name",required=True,choices=[f"T{i:02}" for i in range(1,13)])
    p=subs.add_parser("demo");p.add_argument("--output",default="reports/offline")
    p=subs.add_parser("run");p.add_argument("--config",default="config/local.example.json")
    p=subs.add_parser("download");p.add_argument("--url",required=True);p.add_argument("--output",required=True)
    args=parser.parse_args(argv)
    from . import entities
    from .quality import quality,export_products,release_reviews
    from .ingest import ingest
    command=args.command
    try:
        if command=="init":result=init(args.db)
        elif command=="ingest":result=ingest(args.source,args.db)
        elif command=="integrate":result=entities.integrate(args.db,args.input,args.rule_version)
        elif command=="crawl":
            from .crawler import crawl
            result=crawl(args.db,args.snapshots,args.limit,args.delay)
        elif command=="crawl-inventory":
            from .inventory import close_inventory
            result=close_inventory(args.db,args.snapshots,args.output,args.limit)
        elif command=="quality":
            result=quality(args.db,args.output,full_integrity=True,source_audit=args.source_audit)
            if args.require_full and not result["raw_review_release_ready"]:
                emit(result);return 2
        elif command=="export":result=export_products(args.db,args.output)
        elif command=="release":result=release_reviews(args.db,args.output,source_audit=args.source_audit)
        elif command=="lineage":result=entities.query_lineage(args.db,args.entity_type,args.entity_id,args.field)
        elif command=="impact":result=entities.impact(args.db,args.source_id)
        elif command=="product":result=entities.product_lineage(args.db,args.product_id)
        elif command=="person":result=entities.person_lineage(args.db,args.person_id)
        elif command=="evaluate":result=entities.evaluate_pairs(args.input,args.entity_type,args.minimum_pairs)
        elif command=="demo":result=demo(args.output)
        elif command=="verify":
            result={"quality":quality(args.db,Path(args.output)/"quality.json",source_audit=args.source_audit or Path(args.output)/"source_audit.json"),"offline":demo(Path(args.output)/"offline")}
            if not result["quality"]["raw_review_release_ready"]:raise ValueError("Full corpus gate failed")
        elif command=="stage":result=stage_command(args)
        elif command=="run":result=run(args.config)
        elif command=="metadata":
            from .metadata import import_ucsd
            result=import_ucsd(args.source,args.db,args.output)
        elif command=="source-audit":
            from .source_audit import audit_source
            result=audit_source(args.source,args.output)
            if not result["certification_ready"]:
                emit(result);return 2
        elif command=="download":
            from .download import download
            result=download(args.url,args.output)
        else:raise ValueError(command)
        emit(result)
        return 0
    except Exception as exc:
        emit({"status":"failed","command":command,"error_type":type(exc).__name__,"error":str(exc),"at":datetime.now(timezone.utc).isoformat()})
        return 1


if __name__=="__main__":raise SystemExit(main())
