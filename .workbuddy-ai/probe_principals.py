import gzip,json,re,unicodedata
from pathlib import Path
root=Path('.'); raw=Path(r'D:\datasets\amazon-movie-etl-entity-lineage\raw')
links=json.loads((root/'reports/real_evidence/explicit_product_work_links.json').read_text(encoding='utf8'))['validated_movies']
wanted={r['imdb_id'] for r in links}
pr={}
with gzip.open(raw/'title.principals.tsv.gz','rt',encoding='utf8') as f:
 h=next(f).rstrip().split('\t')
 for line in f:
  c=line.rstrip('\n').split('\t')
  if c[0] in wanted and c[3] in {'actor','actress','self','director'}: pr.setdefault(c[0],[]).append(dict(zip(h,c)))
pids={x['nconst'] for rows in pr.values() for x in rows}; names={}
with gzip.open(raw/'name.basics.tsv.gz','rt',encoding='utf8') as f:
 h=next(f).rstrip().split('\t')
 for line in f:
  c=line.rstrip('\n').split('\t')
  if c[0] in pids: names[c[0]]=dict(zip(h,c))
def norm(x):
 x=unicodedata.normalize('NFKD',x).encode('ascii','ignore').decode().casefold(); return re.sub(r'[^a-z0-9]+',' ',x).strip()
def token(x): return set(norm(x).split())
out=[]
for r in links:
 for item in pr.get(r['imdb_id'],[]):
  canon=names.get(item['nconst'],{}).get('primaryName','')
  if not canon: continue
  for field,rawval in [('Actors',r['fields'].get('Actors','')),('Directors',r['fields'].get('Directors',r['fields'].get('Director','')))]:
   for src in [x.strip() for x in rawval.split(',') if x.strip()]:
    if norm(src)!=norm(canon) and (token(src)<=token(canon) or token(canon)<=token(src) or token(src)&token(canon)):
     out.append({'product':r['product_id'],'title':r['product_title'],'tconst':r['imdb_id'],'field':field,'source_name':src,'canonical_name':canon,'nconst':item['nconst'],'category':item['category'],'match':len(token(src)&token(canon))})
print(json.dumps({'works':len(wanted),'principal_rows':sum(map(len,pr.values())),'people':len(names),'variants':out[:100],'variant_count':len(out)},ensure_ascii=False,indent=2))
