"""Run every catalogue query against the relational star schema (SQLite) to validate SQL."""
import sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dwlib.queries import QUERIES, normalise_params

con = sqlite3.connect(str(ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'))
con.execute('PRAGMA temp_store=MEMORY')
con.execute('PRAGMA cache_size=-200000')
for q in QUERIES:
    params = normalise_params(q, {})
    t = time.perf_counter()
    try:
        cur = con.execute(q['sqlite'], params)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        ms = (time.perf_counter() - t) * 1000
        sample = rows[:2]
        print(f"{q['id']} {q['title']} | rows={len(rows)} {ms:.0f}ms | {cols} | {str(sample)[:160]}", flush=True)
    except Exception as e:
        print(f"{q['id']} ERROR {type(e).__name__}: {e}", flush=True)
con.close()
