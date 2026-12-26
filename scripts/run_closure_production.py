"""Durable, isolated production PDI acceptance using the complete seeded corpus."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import traceback

ROOT=Path(__file__).resolve().parents[1]
REPORT=ROOT/'reports/closure_20261107/production'
DATA=Path('D:/datasets/amazon-movie-etl-entity-lineage')
DB=DATA/'acceptance_20261107/warehouse.sqlite'


def status(state,**extra):
    value=dict(state=state,at=datetime.now(timezone.utc).isoformat(),**extra)
    (REPORT/'run_status.json').write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(value,ensure_ascii=False),flush=True)


def run():
    REPORT.mkdir(parents=True,exist_ok=True)
    config=json.loads((ROOT/'config/local.example.json').read_text(encoding='utf-8-sig'))
    source=Path(config['db']);wal=Path(str(source)+'-wal')
    if wal.exists() and wal.stat().st_size:
        raise ValueError('Source warehouse has an active WAL; no unsafe file copy allowed')
    resume = '--resume' in sys.argv
    if DB.exists() and not resume:
        raise ValueError('Acceptance database already exists; inspect previous run rather than overwrite')
    DB.parent.mkdir(parents=True,exist_ok=True)
    before=source.stat()
    status('copying_full_production_database',source=str(source),target=str(DB))
    if not resume:
        shutil.copyfile(source,DB)
    elif not (REPORT/'seed.json').exists():
        raise ValueError('Cannot resume without the original seed manifest')
    after=source.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns) or (wal.exists() and wal.stat().st_size):
        raise ValueError('Source changed during copy')
    seed=dict(source=str(source),target=str(DB),bytes=before.st_size,source_mtime_ns=before.st_mtime_ns,
        mode='Full-corpus seeded idempotence/resume acceptance; not a cold empty-database rebuild.',
        baseline_handoff=str(ROOT/'reports/production/data_handoff.json'))
    (REPORT/'seed.json').write_text(json.dumps(seed,ensure_ascii=False,indent=2),encoding='utf8')
    metadata=DB.parent/'combined_metadata.jsonl'
    inputs=[Path(config['metadata']),*[ROOT/Path(p) for p in config['supplemental_evidence']]]
    with sqlite3.connect('file:'+DB.as_posix()+'?mode=ro',uri=True) as con:
        inventory={r[0] for r in con.execute('SELECT product_id FROM product')}
    con.close()
    membership=dict(accepted=0,excluded_outside_inventory=[])
    with metadata.open('wb') as out:
        for path in inputs:
            with path.open('r',encoding='utf-8-sig') as stream:
                for line in stream:
                    if not line.strip():continue
                    row=json.loads(line)
                    if row.get('product_id') and row['product_id'] not in inventory:
                        membership['excluded_outside_inventory'].append(dict(product_id=row['product_id'],source=str(path),source_id=row.get('source_id')))
                        continue
                    membership['accepted']+=1
                    # Relocate a declared local snapshot, preserving its bytes
                    # and checksum. Historical reports remain unchanged.
                    snapshot=row.get('snapshot_path')
                    if snapshot and not Path(snapshot).exists():
                        old='C:\\Users\\34894\\OneDrive\\桌面\\数据存储与管理'
                        relocated=snapshot.replace(old,str(ROOT))
                        if not Path(relocated).exists():
                            raise ValueError('Missing relocated snapshot: '+snapshot)
                        row['snapshot_path']=relocated
                    out.write((json.dumps(row,ensure_ascii=False)+'\n').encode('utf8'))
    (REPORT/'metadata_membership.json').write_text(json.dumps(membership,ensure_ascii=False,indent=2),encoding='utf8')
    config.update(db=str(DB),metadata=str(metadata),reports=str(REPORT),source_audit=str(REPORT/'source_audit.json'),snapshots=str(DB.parent/'snapshots'))
    (ROOT/'config/acceptance_20261107.json').write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf8')
    cmd=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/'scripts/run_pdi.ps1'),
         '-PdiHome','D:/tools/amazon-etl/pdi/9.4.0.0-343/data-integration',
         '-JavaHome','D:/tools/amazon-etl/java/temurin-11.0.32.1/jdk-11.0.32.1+1-jre',
         '-ProjectRoot',str(ROOT),'-DbPath',str(DB),'-SourcePath',config['source'],
         '-SnapshotDir',str(DB.parent/'snapshots'),'-MetadataPath',str(metadata),
         '-ReportDir',str(REPORT),'-CrawlLimit','100']
    status('pdi_running',command=cmd,seed=seed)
    result=subprocess.run(cmd,cwd=ROOT,check=False)
    if result.returncode:raise RuntimeError(f'PDI returned {result.returncode}; inspect Kitchen/stage logs')
    status('pdi_complete_building_handoff',exit_code=result.returncode)
    result=subprocess.run([sys.executable,str(ROOT/'scripts/build_data_handoff.py'),'--config',str(ROOT/'config/acceptance_20261107.json'),
        '--output',str(REPORT/'data_handoff.json')],cwd=ROOT,check=False)
    if result.returncode:raise RuntimeError('Post-PDI data handoff failed')
    status('complete',pdi_exit_code=0,handoff=str(REPORT/'data_handoff.json'),db=str(DB))


if __name__=='__main__':
    try:run()
    except Exception as exc:
        REPORT.mkdir(parents=True,exist_ok=True)
        status('failed',error=str(exc),traceback=traceback.format_exc());raise
