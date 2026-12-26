import gzip,json,sqlite3,re,hashlib,unicodedata
from pathlib import Path
from collections import defaultdict
import sys
sys.path.insert(0,str(Path('.').resolve()))
from amazon_etl.imdb import candidate_title_key
from amazon_etl.entities import key_text
from scripts.build_real_evidence import EmbeddedDetails
raw=Path(r'D:\datasets\amazon-movie-etl-entity-lineage\raw'); dbp=Path(r'D:\datasets\amazon-movie-etl-entity-lineage\warehouse.sqlite')
with sqlite3.connect(f'file:{dbp.as_posix()}?mode=ro',uri=True) as db: inv={r[0] for r in db.execute('select product_id from product')}
products={}; keys=set(); total=0
with gzip.open(raw/'meta_Movies_and_TV.json.gz','rt',encoding='utf8') as f:
 for no,line in enumerate(f,1):
  row=json.loads(line);total+=1
  a=row.get('asin'); t=str(row.get('title') or '').strip()
  if a not in inv or not t:continue
  cats=[x for x in (row.get('category') or []) if isinstance(x,str)]; desc=row.get('description') or [];desc=desc if isinstance(desc,list) else [desc];fields={}
  for d in desc:
   if isinstance(d,str) and 'detail-bullets' in d:
    p=EmbeddedDetails();p.feed(d)
    if len(p.fields)>len(fields):fields=p.fields
  txt=' | '.join(cats)+' | '+str(fields.get('Format',''))+' | '+t
  if re.search(r'\b(?:complete|entire)\s+(?:series|season)|\bseason\s*\d+|\b(?:trilogy|box set|collection|double feature|triple feature)\b|\bconcert\b|music videos? & concerts|\btelevision\b|\btv shows\b',txt,re.I):continue
  carrier=sorted({n for n,p in [('Blu-ray',r'\bblu[ -]?ray\b'),('DVD',r'\bdvd\b'),('VHS',r'\bvhs\b'),('LaserDisc',r'\blaserdisc\b')] if re.search(p,txt,re.I)})
  item={'asin':a,'title':t,'cats':cats,'fields':fields,'carrier':carrier,'line':no}
  if a not in products or (len(fields),len(carrier))>(len(products[a]['fields']),len(products[a]['carrier'])):products[a]=item
keys={candidate_title_key(p['title']) for p in products.values()}
allworks=defaultdict(dict); basics=raw/'title.basics.tsv.gz'
with gzip.open(basics,'rt',encoding='utf8') as f:
 h=next(f).rstrip().split('\t')
 for no,line in enumerate(f,2):
  c=line.rstrip('\n').split('\t')
  if len(c)!=9:continue
  r=dict(zip(h,c))
  for k in {candidate_title_key(r['primaryTitle']),candidate_title_key('' if r['originalTitle']=='\\N' else r['originalTitle'])}:
   if k in keys:allworks[k][r['tconst']]=r
unique={k:next(iter(v.values())) for k,v in allworks.items() if len(v)==1}
by=defaultdict(list)
for p in products.values():
 k=candidate_title_key(p['title']);w=unique.get(k)
 if w and w['titleType']=='movie':
  p['work']={'tconst':w['tconst'],'title':w['primaryTitle'],'year':w['startYear']};by[w['tconst']].append(p)
pairs=[]
for t,g in by.items():
 g=sorted({x['asin']:x for x in g}.values(),key=lambda x:x['asin'])
 for i,a in enumerate(g):
  for b in g[i+1:]:
   if a['carrier'] and b['carrier'] and a['carrier']!=b['carrier']:
    pairs.append({'work':a['work'],'left':{k:a[k] for k in ['asin','title','carrier','cats','line']},'right':{k:b[k] for k in ['asin','title','carrier','cats','line']}})
print(json.dumps({'products':len(products),'title_keys':len(keys),'unique_across_all_titles':len(unique),'unique_movie_work_products':sum(map(len,by.values())),'unique_movie_work_groups':len(by),'all_cross_carrier_pairs':len(pairs),'examples':pairs[:50]},ensure_ascii=False,indent=2))
