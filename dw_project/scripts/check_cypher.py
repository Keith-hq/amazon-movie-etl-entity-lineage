"""Validate every catalogue query against Neo4j (Cypher)."""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dwlib.queries import QUERIES, normalise_params
from neo4j import GraphDatabase

driver = GraphDatabase.driver('bolt://127.0.0.1:7687', auth=None)
with driver.session() as s:
    for q in QUERIES:
        params = normalise_params(q, {})
        t = time.perf_counter()
        try:
            res = s.run(q['cypher'], **params)
            rows = [r.data() for r in res]
            ms = (time.perf_counter() - t) * 1000
            keys = list(rows[0].keys()) if rows else []
            print(f"{q['id']} | rows={len(rows)} {ms:.0f}ms | {keys} | {str(rows[:2])[:170]}", flush=True)
        except Exception as e:
            print(f"{q['id']} ERROR {type(e).__name__}: {str(e)[:300]}", flush=True)
driver.close()
