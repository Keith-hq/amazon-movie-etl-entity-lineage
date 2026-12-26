"""Build prospective, entity-disjoint AI-assisted challenge samples after freeze.

No matcher is imported or called. Source identifiers/biographies and original
product records justify suggestions. Suggestions remain unlabelled until human
confirmation. This is a stratified challenge set, not a population estimate.
"""
from __future__ import annotations
from collections import defaultdict, Counter
import gzip
import hashlib
import html
import itertools
import json
from pathlib import Path
import re
import sys
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'evaluation/final_holdout'
DATA=Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
SEED='assignment-final-20261107-v1'
NOW=datetime.now(timezone.utc).isoformat()
SHA={'title.basics.tsv.gz':'a651030038a352ba561b3d625f1d41eeafaa2b4f62d86260bf95163bce33675f',
     'name.basics.tsv.gz':'28b568fe1a88f73ffa59ad48652f2b6ce736fb57da805ff3a219d7d30737f4d8'}
UCSD_SHA='b7362b6c0bf92a6c47fbbb7855aea2bffd45042f6f10af73bc3afa3d8716c3e9'
UCSD_URL='https://mcauleylab.ucsd.edu/public_datasets/data/amazon_v2/metaFiles2/meta_Movies_and_TV.json.gz'

def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def sha(x):return hashlib.sha256(x).hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def rank(x):return sha((SEED+dump(x)).encode())
def folded(x):return re.sub(r'[^a-z0-9]','',x.casefold())

def tsv(path):
    with gzip.open(path,'rt',encoding='utf8') as stream:
        header=next(stream).rstrip('\n').split('\t')
        for number,raw in enumerate(stream,1):
            raw=raw.rstrip('\r\n');r=dict(zip(header,raw.split('\t')))
            r.update(source_url='https://datasets.imdbws.com/'+path.name,
                source_file_sha256=SHA[path.name],record_number=number,
                raw_tsv=raw,raw_record_sha256=sha(raw.encode()))
            yield number,r

def movie_side(ev,title=None):
    return dict(title=title or ev['primaryTitle'],imdb_id=ev['tconst'],
        release_year=int(ev['startYear']),source_evidence=ev)

def person_side(ev,name=None,extra=None):
    return dict(name=name or ev['primaryName'],external_id=ev['nconst'],source_evidence=extra or ev)

def pair(kind,left,right,stratum,label,reason,proof=None):
    pid=kind+'_holdout_'+sha(dump([left,right]).encode())[:24]
    loc=lambda s:{k:s['source_evidence'].get(k) for k in ('source_url','record_number','source_file_sha256','raw_record_sha256')}
    return dict(pair_id=pid,left=left,right=right,sampling_stratum=stratum,split='evaluation',
        evaluation_role='prospective_holdout',label=None,annotation_origin='unlabelled',
        annotator=None,annotated_at=None,evidence=None,human_review_confirmed=False,
        review_status='ai_reviewed_pending_human',
        ai_review=dict(reviewer='Codex (AI)',reviewed_at=NOW,method='source_evidence_review_after_matcher_freeze',
            proposed_label=label,confidence='high',reason=reason,
            evidence=dict(left_locator=loc(left),right_locator=loc(right),proof=proof)))

def choose(rows,n):
    values={r['pair_id']:r for r in rows}
    if len(values)<n:raise ValueError(f'Insufficient candidates: {len(values)} < {n}')
    return sorted(values.values(),key=lambda r:rank(r['pair_id']))[:n]

def main():
    freeze=read(OUT/'freeze.json');excluded=set(freeze['excluded_entity_ids'])
    if sha((ROOT/'amazon_etl/entities.py').read_bytes())!=freeze['matcher_sha256']:
        raise ValueError('Frozen matcher changed')
    if (OUT/'summary.json').exists():raise ValueError('Holdout already exists; preserve it')
    catalog=read(ROOT/'reports/catalog_evidence/accepted_products.json')
    products={r['product_id']:r for r in catalog}
    # Candidate source is a previously produced catalogue, explicitly recorded
    # as ascertainment bias. These positives test supported identity cases.
    # General name-only behaviour is assessed separately without input IDs.
    aliases={}
    for r in catalog:
        if r['product_id'] in excluded or r['imdb_id'] in excluded:continue
        for role in ('actors','directors'):
            for it in r['support'][role]:
                p=it['person']
                if (p['nconst'] in excluded or r['brand']==p['primaryName']
                        or folded(r['brand'])!=folded(p['primaryName'])):continue
                ev=dict(source_url=UCSD_URL,source_file_sha256=UCSD_SHA,record_number=r['record_number'],
                    raw_record_sha256=r['raw_record_sha256'],source_field='brand',raw_value=r['brand'])
                left=person_side(p,r['brand'],ev);left['product_id']=r['product_id']
                initial=bool(re.search(r'\b[A-Z]\.',p['primaryName']))
                row=pair('person',left,person_side(p),'initials_punctuation_alias' if initial else 'documented_typographic_alias',True,
                    f"商品原始 brand 为 {r['brand']}；人物表为 {p['primaryName']}。姓名差异涉及标点、大小写或空格；同片演职员记录 {it['credit']['tconst']}→{p['nconst']} 提供身份交叉证据。brand 本身不推断角色。",
                    dict(credit=it['credit'],person=p,product_title=r['product_title'],work=r['imdb_work_evidence'],ascertainment='Previously accepted title-and-credit catalogue; positive-case ascertainment bias disclosed.'))
                aliases.setdefault(p['nconst'],row)
    initials=[r for r in aliases.values() if r['sampling_stratum']=='initials_punctuation_alias']
    person_pos=initials+choose([r for r in aliases.values() if r not in initials],60-len(initials))

    # A small prefix stopping rule is recorded; neither predictions nor labels
    # are used to choose difficult/easy matcher outcomes.
    names=defaultdict(list);person_neg=[]
    for name_scanned,r in tsv(DATA/'name.basics.tsv.gz'):
        if r['nconst'] in excluded or r['nconst'] in aliases:continue
        if not r['birthYear'].isdigit() or not r['deathYear'].isdigit():continue
        for old in names[r['primaryName'].casefold()]:
            if abs(int(old['birthYear'])-int(r['birthYear']))<15 or abs(int(old['deathYear'])-int(r['deathYear']))<10:continue
            if set(old['knownForTitles'].split(',')) & set(r['knownForTitles'].split(',')) - {'\\N'}:continue
            person_neg.append(pair('person',person_side(old),person_side(r),'same_name_incompatible_biographies',False,
                f"同名人物 {r['primaryName']} 的两条原始人物记录具有不同编号和不相容的生卒信息：{old['birthYear']}–{old['deathYear']} 对 {r['birthYear']}–{r['deathYear']}；代表作品无交集，不能仅凭同名合并。"))
        names[r['primaryName'].casefold()].append(r)
        if len(person_neg)>=300:break
    persons=person_pos+choose(person_neg,60)

    versions=[];groups=defaultdict(list)
    for r in catalog:
        if r['product_id'] not in excluded and r['imdb_id'] not in excluded:groups[r['imdb_id']].append(r)
    for work,items in groups.items():
        for a,b in itertools.combinations(items,2):
            # Distinct ASIN alone is not called a distinct edition.
            if a['product_title']==b['product_title'] and a['edition']==b['edition']:continue
            sides=[]
            for r in (a,b):
                ev=dict(source_url=UCSD_URL,source_file_sha256=UCSD_SHA,record_number=r['record_number'],
                    raw_record_sha256=r['raw_record_sha256'],product_title=r['product_title'],edition=r['edition'],support=r['support'])
                s=movie_side(r['imdb_work_evidence'],r['product_title']);s.update(product_id=r['product_id'],source_evidence=ev);sides.append(s)
            versions.append(pair('movie',*sides,'separate_product_editions',True,
                f"商品 {a['product_id']} 和 {b['product_id']} 的原始片名/载体标记不同，同片演职员及独立作品记录共同指向 {work}；作品可合并，两个商品及版本字段必须分开保留。",
                dict(work=a['imdb_work_evidence'],ascertainment='Supported catalogue positive stratum, not random product coverage.')))
    chosen_versions=choose(versions,min(10,len(versions)))
    titles=defaultdict(list);movie_pos=[];movie_neg=[]
    for title_scanned,r in tsv(DATA/'title.basics.tsv.gz'):
        if r['tconst'] in excluded or r['tconst'] in groups:continue
        if r['titleType']!='movie' or not r['startYear'].isdigit():continue
        if r['primaryTitle']!=r['originalTitle']:
            movie_pos.append(pair('movie',movie_side(r),movie_side(r,r['originalTitle']),'primary_original_title_variant',True,
                f"作品表同一原始记录 {r['tconst']} 明确列出 primaryTitle={r['primaryTitle']}、originalTitle={r['originalTitle']}；两者为同一作品的标题形式。"))
        for old in titles[r['primaryTitle'].casefold()]:
            if abs(int(old['startYear'])-int(r['startYear']))>=10:
                movie_neg.append(pair('movie',movie_side(old),movie_side(r),'same_title_different_era',False,
                    f"同名作品 {r['primaryTitle']} 在独立作品表中为 {old['tconst']}（{old['startYear']}）与 {r['tconst']}（{r['startYear']}），应保留为两部电影。此证据不额外推断是否为翻拍关系。"))
        titles[r['primaryTitle'].casefold()].append(r)
        if len(movie_pos)>=2000 and len(movie_neg)>=1000:break
    movies=chosen_versions+choose(movie_pos,60-len(chosen_versions))+choose(movie_neg,60)
    queues={'movie':movies,'person':persons}

    # Re-read every selected product's ORIGINAL line, not only the derived
    # catalogue. An incorrect brand/title/offset must abort the preparation.
    wanted={s['product_id'] for q in queues.values() for r in q for s in (r['left'],r['right']) if s.get('product_id')}
    verified={}
    with gzip.open(DATA/'meta_Movies_and_TV.json.gz','rb') as stream:
        for number,raw in enumerate(stream,1):
            p=json.loads(raw)
            if p.get('asin') not in wanted:continue
            item=products[p['asin']]
            if number!=item['record_number']:continue
            if sha(raw)!=item['raw_record_sha256']:
                raise ValueError('Product raw source locator mismatch: '+p['asin'])
            if p.get('brand','')!=item['brand'] or html.unescape(p.get('title','')).strip()!=item['product_title']:
                raise ValueError('Product title/brand differs from the source: '+p['asin'])
            verified[p['asin']]=dict(record_number=number,raw_record_sha256=item['raw_record_sha256'])
    if set(verified)!=wanted:raise ValueError('Missing product source records')
    selected_ids=set()
    for kind,rows in queues.items():
        rows.sort(key=lambda r:rank(r['pair_id']))
        for r in rows:
            for s in (r['left'],r['right']):
                for k in ('imdb_id','external_id','product_id'):
                    if s.get(k):selected_ids.add(s[k])
        (OUT/f'{kind}_pairs.ai_reviewed.jsonl').write_text(''.join(dump(r)+'\n' for r in rows),encoding='utf8')
    overlap=selected_ids & excluded
    if overlap:raise ValueError('Entity leakage: '+str(sorted(overlap)))
    summary=dict(prepared_at=NOW,matcher_frozen_at=freeze['frozen_at'],matcher_sha256=freeze['matcher_sha256'],
        entity_overlap_with_recorded_development_and_old_evaluation=sorted(overlap),
        sampled_entity_ids=sorted(selected_ids),source_scans=dict(name_rows=name_scanned,title_rows=title_scanned),
        verified_product_records=verified,
        entities={kind:dict(pairs=len(q),positive=sum(r['ai_review']['proposed_label'] for r in q),
            strata=dict(Counter(r['sampling_stratum'] for r in q)),sha256=sha((OUT/f'{kind}_pairs.ai_reviewed.jsonl').read_bytes())) for kind,q in queues.items()},
        human_approval_status='pending_new_explicit_review',
        limitations=['Evidence-stratified convenience challenge set; not random or a population accuracy estimate.',
            'Catalogue-positive stratum was prefiltered by independent title/credit logic; report ascertainment bias.',
            'ID-present and masked performance must be reported separately.',
            'Past acceptance of old labels is not acceptance of this new sample.'])
    (OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    template=(ROOT/'data/annotation_page.html').read_text(encoding='utf8')
    template=template.replace('电影与人物 AI 初评 · 人工审核','新增独立留出集 · AI 初评与人工审核')
    payload=dump(dict(queues=queues,hints=dict(movie={},person={}),approved_batch=None)).replace('<','\\u003c')
    (OUT/'index.html').write_text(template.replace('__CANDIDATE_DATA__',payload),encoding='utf8')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('sampled_entity_ids','verified_product_records')},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
