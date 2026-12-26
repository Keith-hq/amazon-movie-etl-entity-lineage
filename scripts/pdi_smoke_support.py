"""Use script arguments, avoiding Windows PowerShell's python -c quote loss."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

p=argparse.ArgumentParser();p.add_argument('command',choices=['generate','counts']);p.add_argument('paths',nargs='+')
a=p.parse_args()
if a.command=='generate':
    import pdi.build_artifacts as b
    b.ROOT=Path(a.paths[0]);b.make_job('SMOKE',[('INIT','SHELL'),('T01','TRANS'),('T02','TRANS')])
else:
    results=[]
    for path in a.paths:
        with closing(sqlite3.connect(path)) as db:
            results.append(dict(db=path,counts={t:db.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
                for t in ('review','product','reviewer')},integrity=db.execute('PRAGMA integrity_check').fetchone()[0]))
    print(json.dumps(results))
