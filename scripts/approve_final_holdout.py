"""Record explicit approval of the new frozen holdout without touching old labels."""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.approve_ai_review_batch import apply_confirmation
from amazon_etl.entities import evaluate_pairs,predict_pair
from amazon_etl.quality import write_json


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--statement',required=True);p.add_argument('--reviewer',required=True)
    a=p.parse_args();folder=ROOT/'evaluation/final_holdout';reports=ROOT/'reports/closure_20261107/evaluation';reports.mkdir(parents=True,exist_ok=True)
    target=reports/'approval.json'
    if target.exists():raise ValueError('Approval already recorded; do not overwrite it')
    freeze=json.loads((folder/'freeze.json').read_text(encoding='utf8'));summary=json.loads((folder/'summary.json').read_text(encoding='utf8'))
    if sha(ROOT/'amazon_etl/entities.py')!=freeze['matcher_sha256']:raise ValueError('Frozen matcher changed')
    stamp=datetime.now(timezone.utc)
    approval=dict(approval_id='final_holdout_'+stamp.strftime('%Y%m%dT%H%M%S%fZ'),recorded_at=stamp.isoformat(),
        statement=a.statement,reviewer=a.reviewer,authorization_source='direct_user_reply_in_current_conversation',
        workflow='ai_assisted_human_review',confirmation_mode='explicit_batch_acceptance',
        matcher_sha256=freeze['matcher_sha256'],freeze_sha256=sha(folder/'freeze.json'),
        summary_sha256=sha(folder/'summary.json'),entities={},population_accuracy_certified=False,
        independence='Prospectively frozen; entity-disjoint from recorded development, tests and prior evaluation. Not blind; challenge sampling and positive ascertainment bias disclosed.')
    for kind in ('movie','person'):
        source=folder/f'{kind}_pairs.ai_reviewed.jsonl'
        if sha(source)!=summary['entities'][kind]['sha256']:raise ValueError('AI batch differs from reviewed manifest')
        rows=[json.loads(x) for x in source.read_text(encoding='utf8').splitlines() if x.strip()]
        approved=[apply_confirmation(r,approval) for r in rows]
        output=folder/f'{kind}_pairs.jsonl'
        output.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in approved),encoding='utf8')
        metrics=evaluate_pairs(output,kind)
        masked=deepcopy(approved)
        for r in masked:
            for side in ('left','right'):
                r[side].pop('external_id',None);r[side].pop('imdb_id',None)
        masked_path=reports/f'{kind}_without_ids.diagnostic.jsonl'
        masked_path.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in masked),encoding='utf8')
        diagnostic=evaluate_pairs(masked_path,kind)
        diagnostic.update(scope='Sensitivity diagnostic on the same reviewed pairs with IDs withheld; not an additional human-labelled sample or a population accuracy estimate.')
        strata={}
        for stratum in sorted({r['sampling_stratum'] for r in approved}):
            subset=[r for r in approved if r['sampling_stratum']==stratum]
            strata[stratum]=dict(pairs=len(subset),positive=sum(r['label'] for r in subset),
                decisions=dict(Counter(predict_pair(r['left'],r['right'],kind) for r in subset)))
        errors=[]
        for r in approved:
            decision=predict_pair(r['left'],r['right'],kind)
            if (decision=='auto_merge')!=r['label']:
                errors.append(dict(pair_id=r['pair_id'],decision=decision,label=r['label'],stratum=r['sampling_stratum'],evidence=r['ai_review']))
        write_json(reports/f'{kind}_metrics.json',dict(metrics=metrics,strata=strata,errors=errors))
        write_json(reports/f'{kind}_without_ids.json',diagnostic)
        approval['entities'][kind]=dict(file=str(output.relative_to(ROOT)).replace('\\','/'),sha256=sha(output),
            ai_source_sha256=sha(source),pairs=len(approved),positive=sum(r['label'] for r in approved),
            negative=sum(not r['label'] for r in approved),metrics=metrics,diagnostic=diagnostic)
    write_json(target,approval)
    text=['# 新增独立留出集审核结果','',
        '用户明确接受本批全部AI初评并授权代理代录；原始AI文件保持无人工标签，正式确认另存。',
        '确认原文：'+a.statement,'',
        '匹配器在抽样和初评前固定，实体ID与已记录开发、回归测试及旧评价无交集。本批不是盲评，也不是总体随机样本；目录正例已通过片名和演职员条件筛选，存在选样偏倚。',
        '', '| 对象 | 人工确认 | 正/负 | Precision | Recall | F1 |','|---|---:|---:|---:|---:|---:|']
    for kind,label in [('movie','电影'),('person','人物')]:
        e=approval['entities'][kind];m=e['metrics'];fmt=lambda x:'未定义' if x is None else f'{x:.2%}'
        text.append(f"| {label} | {e['pairs']} | {e['positive']}/{e['negative']} | {fmt(m['precision'])} | {fmt(m['recall'])} | {fmt(m['f1'])} |")
    text+=['','实体编号由源证据支持时的主指标检验身份一致性与防止误合并。去掉编号的诊断单独报告，不能用高主指标宣称姓名文本匹配具有相同效果。未知身份继续送审，未据本批结果修改规则。','']
    for kind in ('movie','person'):
        d=approval['entities'][kind]['diagnostic'];text.append(f"- {kind} 去编号诊断：TP={d['tp']}，FP={d['fp']}，FN={d['fn']}，TN={d['tn']}；待审率 {d['review_rate']:.2%}。")
    text+=['','难例包括12对合集与单片、2对有发行方资料确认的翻拍、7对姓名缩写标点变体、53对其他真实姓名变体及同名生平对照。原先208对和98个存疑条目保留。',
        '翻拍来源：[The Fly 发行方资料](https://www.20thcenturystudios.com/movies/the-fly)、[The Parent Trap 发行方档案](https://d23.com/this-day/the-parent-trap-remake-is-released/)。',
        '确认清单及完整分层指标位于本目录，逐条标签位于 evaluation/final_holdout/。','']
    (reports/'results.md').write_text('\n'.join(text),encoding='utf8')
    print(json.dumps(approval['entities'],ensure_ascii=False,indent=2))

if __name__=='__main__':main()
