"""Append source-verified package/remake controls without changing frozen rules."""
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import shutil
from prepare_final_holdout import (ROOT,OUT,DATA,UCSD_URL,UCSD_SHA,read,sha,dump,
                                  tsv,movie_side,pair,rank)


def main():
    summary=read(OUT/'summary.json')
    if 'supplement' in summary:raise ValueError('Supplement already recorded')
    frozen=read(OUT/'freeze.json');excluded=set(frozen['excluded_entity_ids'])
    base=OUT/'movie_pairs.ai_reviewed.jsonl'
    movies=[json.loads(s) for s in base.read_text(encoding='utf8').splitlines()]
    old_ids={s.get('imdb_id') for r in movies for s in (r['left'],r['right'])}
    catalog=read(ROOT/'reports/catalog_evidence/accepted_products.json')
    works={r['imdb_id']:r['imdb_work_evidence'] for r in catalog if r['imdb_id'] not in excluded}
    packages={}
    for line in (DATA.parent/'metadata/normalized.jsonl').open(encoding='utf8'):
        r=json.loads(line);title=r.get('title','')
        if r['classification']!='collection' or r['product_id'] in excluded or ' / ' not in title:continue
        if not any(w in title.casefold() for w in ('triple feature','double feature','collection','movie pack')):continue
        matches=[w for w in works.values() if len(w['primaryTitle'])>=10 and w['primaryTitle'].casefold() in title.casefold()]
        if matches:packages.setdefault(r['product_id'],(r,max(matches,key=lambda w:len(w['primaryTitle']))))
    selected=sorted(packages,key=rank)[:12]
    wanted={r['record_locator'].split(';')[0].split(':')[1]:asin for asin,(r,w) in packages.items() if asin in selected}
    source={}
    with gzip.open(DATA/'meta_Movies_and_TV.json.gz','rb') as stream:
        for n,raw in enumerate(stream,1):
            if str(n) not in wanted:continue
            p=json.loads(raw);asin=wanted[str(n)]
            if p.get('asin')!=asin:raise ValueError('Package locator mismatch')
            source[asin]=dict(source_url=UCSD_URL,source_file_sha256=UCSD_SHA,record_number=n,
                raw_record_sha256=sha(raw),raw_record=p)
    for asin in selected:
        r,w=packages[asin];ev=source[asin]
        left=dict(title=ev['raw_record']['title'],product_id=asin,classification='collection',source_evidence=ev)
        movies.append(pair('movie',left,movie_side(w),'collection_vs_single_work',False,
            f"商品标题 {left['title']} 明确为多片合集，右侧 {w['primaryTitle']}（{w['startYear']}）为单一作品。整套商品不能与其中一部或任何单一作品合并；多作品关系应单独记录。"))
    spec=[('The Fly','1958','1986','https://www.20thcenturystudios.com/movies/the-fly'),
          ('The Parent Trap','1961','1998','https://d23.com/this-day/the-parent-trap-remake-is-released/')]
    found={}
    for n,r in tsv(DATA/'title.basics.tsv.gz'):
        if r['titleType']=='movie' and r['tconst'] not in excluded:
            for title,a,b,url in spec:
                if r['primaryTitle']==title and r['startYear'] in (a,b):found[(title,r['startYear'])]=r
        if len(found)==4:break
    if len(found)!=4:raise ValueError('Remake source evidence missing')
    for title,a,b,url in spec:
        x,y=found[(title,a)],found[(title,b)]
        movies.append(pair('movie',movie_side(x),movie_side(y),'verified_remake_distinct_works',False,
            f"{title} 的 {a} 与 {b} 年作品具有不同编号。发行方资料明确说明后者为前者的翻拍，翻拍关系不等于同一创作作品。",
            dict(source_url=url,checked_at=summary['prepared_at'],verification_method='Official page read using native web research; paraphrase only',
                finding=f'{b} film is a remake of the {a} film; identity remains separate.')))
    backup=OUT/'before_supplement';backup.mkdir(exist_ok=False)
    for name in ('movie_pairs.ai_reviewed.jsonl','summary.json','index.html'):shutil.copy2(OUT/name,backup/name)
    movies.sort(key=lambda r:rank(r['pair_id']))
    base.write_text(''.join(dump(r)+'\n' for r in movies),encoding='utf8')
    people=[json.loads(s) for s in (OUT/'person_pairs.ai_reviewed.jsonl').read_text(encoding='utf8').splitlines()]
    overlap={s[k] for q in (movies,people) for r in q for s in (r['left'],r['right']) for k in ('product_id','imdb_id','external_id') if s.get(k)} & excluded
    if overlap:raise ValueError('Entity overlap: '+str(overlap))
    summary['entities']['movie']=dict(pairs=len(movies),positive=sum(r['ai_review']['proposed_label'] for r in movies),
        strata=dict(Counter(r['sampling_stratum'] for r in movies)),sha256=sha(base.read_bytes()))
    summary['supplement']=dict(collections=len(selected),remakes=len(spec),sources=[x[-1] for x in spec],
        method='Prospective evidence controls added before matcher execution and human approval.',
        previous_summary_sha256=sha((backup/'summary.json').read_bytes()))
    (OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    template=(ROOT/'data/annotation_page.html').read_text(encoding='utf8').replace('电影与人物 AI 初评 · 人工审核','新增独立留出集 · AI 初评与人工审核')
    payload=dump(dict(queues=dict(movie=movies,person=people),hints=dict(movie={},person={}),approved_batch=None)).replace('<','\\u003c')
    (OUT/'index.html').write_text(template.replace('__CANDIDATE_DATA__',payload),encoding='utf8')
    print(json.dumps(summary['entities'],ensure_ascii=False,indent=2))

if __name__=='__main__':main()
