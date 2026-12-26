"""Verify source-evidenced edition and name examples against the live warehouse.

This read-only check proves the examples were integrated. It does not supply
independent human labels or measure population matching accuracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify(db_path, output):
    paths = [ROOT / "reports/real_evidence/agent_verified_examples.json",
             ROOT / "reports/catalog_evidence/agent_verified_examples.json"]
    explicit, catalog = map(read, paths)
    pairs = {tuple(sorted((p['left']['product_id'], p['right']['product_id']))): p
             for source in (explicit, catalog)
             for p in source.get('movie_cross_version_same_work', [])}
    aliases, edition_results, alias_results, excluded = explicit['person_alias_merge_pairs'], [], [], []
    cluster_results=[]
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA cache_size=-524288')
        # Materialize each current-relation view once. Repeating its lineage
        # joins for every example rebuilds SQLite automatic indexes repeatedly.
        mappings = {}
        for row in db.execute('''SELECT DISTINCT pm.product_id, m.movie_id, m.imdb_id
                FROM current_product_movie pm JOIN movie m USING(movie_id)'''):
            mappings.setdefault(row[0], []).append(row)
        print('Current product mappings read', flush=True)
        # Audit every actual multi-product work as a whole, including clusters
        # larger than two. Compare original source identities rather than only
        # trusting pair decisions, which could hide transitive inconsistencies.
        groups={}
        for product,rows in mappings.items():
            for _,work,external in rows:groups.setdefault((work,external),set()).add(product)
        groups={key:products for key,products in groups.items() if len(products)>1}
        targets={p for products in groups.values() for p in products}
        original={}
        if targets:
            placeholders=','.join('?' for _ in targets)
            for product,work,raw in db.execute('SELECT pm.product_id,pm.movie_id,s.raw_json FROM product_movie pm JOIN source_record s USING(source_record_id) WHERE s.is_current=1 AND pm.product_id IN ('+placeholders+')',sorted(targets)):
                original.setdefault((product,work),[]).append(json.loads(raw))
        for (work,external),products in sorted(groups.items()):
            members=[]
            for product in sorted(products):
                source_rows=original.get((product,work),[])
                identities={r.get('imdb_id') for r in source_rows if r.get('imdb_id')}
                snapshots=[]
                for r in source_rows:
                    if not r.get('imdb_id'):continue
                    path=Path(r.get('snapshot_path',''))
                    verified=path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==r.get('snapshot_sha256')
                    snapshots.append(dict(path=str(path),sha256=r.get('snapshot_sha256'),passed=verified))
                members.append(dict(product_id=product,source_identities=sorted(identities),snapshots=snapshots,
                    passed=identities=={external} and bool(snapshots) and all(s['passed'] for s in snapshots)))
            cluster_results.append(dict(movie_id=work,imdb_id=external,members=members,passed=all(m['passed'] for m in members)))
        cast = set(db.execute("SELECT DISTINCT movie_id, person_id FROM current_movie_person WHERE role='cast'"))
        print('Current cast relations read', flush=True)
        for ids, pair in sorted(pairs.items()):
            work = pair['left']['imdb_id']
            rows = [row for product in ids for row in mappings.get(product, [])]
            passed = (len(rows) == 2 and {r[0] for r in rows} == set(ids)
                      and len({r[1] for r in rows}) == 1 and {r[2] for r in rows} == {work})
            edition_results.append(dict(product_ids=ids, imdb_id=work, mappings=rows, passed=passed))
        for item in aliases:
            product = item['product_id']
            if not db.execute('SELECT 1 FROM product WHERE product_id=?', (product,)).fetchone():
                excluded.append(dict(product_id=product, source_name=item['source_name'],
                                     reason='Supplemental source product outside review inventory'))
                continue
            works = {row[1] for row in mappings.get(product, []) if row[2] == item['imdb_id']}
            person_ids = [p[0] for p in db.execute('SELECT person_id FROM person WHERE external_id=?', (item['external_id'],))
                          if any((work, p[0]) in cast for work in works)]
            names = set()
            if len(person_ids) == 1:
                names = {r[0] for r in db.execute('''SELECT a.name FROM person_alias a
                    JOIN source_record s USING(source_record_id)
                    WHERE a.person_id=? AND s.is_current=1''', (person_ids[0],))}
            required = {item['source_name'], item['canonical_name']}
            alias_results.append(dict(product_id=product, imdb_id=item['imdb_id'],
                external_id=item['external_id'], source_name=item['source_name'],
                canonical_name=item['canonical_name'], person_ids=person_ids,
                passed=len(person_ids) == 1 and required <= names))
    result = dict(generated_at=datetime.now(timezone.utc).isoformat(), database=str(db_path.resolve()),
        database_bytes=db_path.stat().st_size, database_mtime_ns=db_path.stat().st_mtime_ns,
        evidence_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        cross_version_pairs=len(edition_results), cross_version_distinct_works=len({r['imdb_id'] for r in edition_results}),
        aliases_in_inventory=len(alias_results), supplemental_only_aliases=excluded,
        editions=edition_results, aliases=alias_results, human_annotation=False,
        merged_clusters=cluster_results,merged_cluster_count=len(cluster_results),
        cluster_audit_scope='Every current multi-product work: source identity agreement and snapshot hashes. Structural evidence check; not a new human-labelled sample.',
        scope='Production integration of agent-verified real-source examples; not independent accuracy evaluation')
    result['passed'] = (len(edition_results) >= 5 and len(alias_results) >= 5
                        and bool(cluster_results) and all(r['passed'] for r in edition_results + alias_results + cluster_results))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config/local.example.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/production/example_verification.json')
    args = parser.parse_args()
    report = verify(Path(read(args.config)['db']), args.output)
    print(json.dumps({k: report[k] for k in ('passed', 'cross_version_pairs', 'cross_version_distinct_works', 'aliases_in_inventory')}))
    raise SystemExit(0 if report['passed'] else 1)
