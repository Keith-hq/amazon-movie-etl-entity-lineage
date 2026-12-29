"""Draw benchmark charts (PNG) from benchmark_results.json and print summary statistics."""
import json, statistics
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
res = json.loads((ROOT / 'data' / 'benchmarks' / 'benchmark_results.json').read_text(encoding='utf-8'))
rows = res['results']
figdir = ROOT / 'reports' / 'figures'; figdir.mkdir(parents=True, exist_ok=True)
plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
plt.rcParams['axes.unicode_minus'] = False
ids = [e['id'] for e in rows]
x = np.arange(len(rows)); w = 0.27
fig, ax = plt.subplots(figsize=(16, 6))
for i, (b, c) in enumerate([('sqlite', '#2563eb'), ('spark', '#ea580c'), ('neo4j', '#059669')]):
    ax.bar(x + (i - 1) * w, [max(e['backends'][b]['median_ms'], 0.01) for e in rows], width=w, color=c, label={'sqlite': 'SQLite 星型模型', 'spark': 'Spark + Parquet', 'neo4j': 'Neo4j 图数据库'}[b])
ax.set_yscale('log'); ax.set_ylabel('中位执行时间 (ms, 对数刻度)'); ax.set_xticks(x); ax.set_xticklabels(ids, rotation=0, fontsize=9)
ax.set_title(f'{len(rows)} 条查询在三种存储模型上的中位执行时间（预热 {res["warmups"]} 次 + 计时 {res["repeats"]} 次）'); ax.grid(axis='y', alpha=.3); ax.legend(loc='upper right')
fig.tight_layout(); fig.savefig(figdir / 'benchmark_all_queries.png', dpi=130); plt.close(fig)

cats = {}
for e in rows:
    cats.setdefault(e['category'], {'sqlite': [], 'spark': [], 'neo4j': []})
    for b in ('sqlite', 'spark', 'neo4j'):
        cats[e['category']][b].append(e['backends'][b]['median_ms'])
fig, ax = plt.subplots(figsize=(11, 4.5))
cx = np.arange(len(cats))
for i, (b, c) in enumerate([('sqlite', '#2563eb'), ('spark', '#ea580c'), ('neo4j', '#059669')]):
    ax.bar(cx + (i - 1) * w, [statistics.mean(v[b]) for v in cats.values()], width=w, color=c, label=b)
ax.set_yscale('log'); ax.set_ylabel('平均中位耗时 (ms, 对数刻度)'); ax.set_xticks(cx); ax.set_xticklabels(list(cats.keys()))
ax.set_title('按查询类别的平均耗时'); ax.grid(axis='y', alpha=.3); ax.legend()
fig.tight_layout(); fig.savefig(figdir / 'benchmark_category_avg.png', dpi=130); plt.close(fig)

# summary stats
print('queries', len(rows), 'consistent', sum(e['consistent'] for e in rows))
for b in ('sqlite', 'spark', 'neo4j'):
    vals = [e['backends'][b]['median_ms'] for e in rows]
    print(b, 'median-of-medians', round(statistics.median(vals), 2), 'total', round(sum(vals), 1), 'fastest count', sum(1 for e in rows if e['backends'][b]['median_ms'] == min(x['backends'][k]['median_ms'] for k in ('sqlite', 'spark', 'neo4j') for x in [e])))
print('\nper query medians:')
for e in rows:
    print(e['id'], e['category'], 'sqlite', e['backends']['sqlite']['median_ms'], 'spark', e['backends']['spark']['median_ms'], 'neo4j', e['backends']['neo4j']['median_ms'], 'rows', e['backends']['sqlite']['rows'], 'ok', e['consistent'])
