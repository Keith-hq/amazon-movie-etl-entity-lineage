import gzip,json,re,sqlite3,hashlib,sys,unicodedata
from collections import defaultdict
from pathlib import Path
sys.path.insert(0,str(Path('.').resolve()))
from scripts.build_real_evidence import EmbeddedDetails
from amazon_etl.imdb import candidate_title_key
def read_tsv(path, expected):
 with gzip.open(path,'rb') as stream:
  header=stream.readline().decode('utf8').rstrip('\r\n').split('\t')
  if header != expected: raise ValueError((path,header))
  for n,raw in enumerate(stream,2):
   cols=raw.decode('utf8').rstrip('\r\n').split('\t')
   if len(cols)!=len(expected): continue
   yield n,raw,dict(zip(expected,cols))
from amazon_etl.entities import key_text
raw=Path(r'D:\datasets\amazon-movie-etl-entity-lineage\raw'); dbp=Path(r'D:\datasets\amazon-movie-etl-entity-lineage\warehouse.sqlite')
with sqlite3.connect(f'file:{dbp.as_posix()}?mode=ro',uri=True) as db: inventory={r[0] for r in db.execute('select product_id from product')}
products={}; by_title=defaultdict(list); meta_n=0
with gzip.open(raw/'meta_Movies_and_TV.json.gz','rt',encoding='utf8') as f:
 for num,line in enumerate(f,1):
  row=json.loads(line); meta_n+=1; asin=row.get('asin'); title=unicodedata.normalize('NFKC',str(row.get('title') or '')).strip()
  if not asin or asin not in inventory or not title: continue
  cats=row.get('category') or []; cats=[str(x) for x in cats if isinstance(x,str)]
  desc=row.get('description') or []; desc=desc if isinstance(desc,list) else [desc]
  fields={}
  for d in desc:
   if not isinstance(d,str) or 'detail-bullets' not in d: continue
   p=EmbeddedDetails(); p.feed(d)
   if len(p.fields)+len(p.links)>len(fields): fields=p.fields
  item={'asin':asin,'title':title,'categories':cats,'fields':fields,'line':num,'format':[]}
  text=' | '.join(cats)+' | '+str(fields.get('Format',''))+' | '+title
  if re.search(r'\b(?:live\s+in\s+concert|concert\s+film|concert\s+collection)\b|music videos? & concerts',text,re.I): item['excluded']='concert'
  elif re.search(r'\b(?:complete|entire)\s+(?:series|season)|\bseason\s*\d+|\b(?:trilogy|box set|collection|double feature|triple feature)\b',title,re.I): item['excluded']='package_or_series'
  item['format']=sorted({label for label,pat in [('Blu-ray',r'\bblu[ -]?ray\b'),('DVD',r'\bdvd\b'),('VHS',r'\bvhs\b'),('LaserDisc',r'\blaserdisc\b')] if re.search(pat,text,re.I)})
  old=products.get(asin)
  score=lambda x: (bool(x['fields'].get('Directors') or x['fields'].get('Director')),bool(x['fields'].get('Actors')),bool(x['format']))
  if old is None or score(item)>score(old): products[asin]=item
keys={candidate_title_key(x['title']) for x in products.values() if not x.get('excluded')}; works=defaultdict(dict)
basics=raw/'title.basics.tsv.gz'; bas_sha=hashlib.sha256(basics.read_bytes()).hexdigest()
for n,b,r in read_tsv(basics,['tconst','titleType','primaryTitle','originalTitle','isAdult','startYear','endYear','runtimeMinutes','genres']):
 if r['titleType']!='movie': continue
 for k in {candidate_title_key(r['primaryTitle']),candidate_title_key('' if r['originalTitle']=='\\N' else r['originalTitle'])}:
  if k in keys: works[k][r['tconst']]=r
unique={k:next(iter(v.values())) for k,v in works.items() if len(v)==1}
chosen=[p for p in products.values() if not p.get('excluded') and candidate_title_key(p['title']) in unique]
titles={w['tconst']:w for w in unique.values()}; wanted=set(titles)
crew=defaultdict(set); needed_people=set()
for n,b,r in read_tsv(raw/'title.crew.tsv.gz',['tconst','directors','writers']):
 if r['tconst'] in wanted:
  if r['directors']!='\\N': crew[r['tconst']].update(r['directors'].split(',')); needed_people.update(r['directors'].split(','))
principals=defaultdict(list)
# Reader calls gzip streaming and filters all 100M rows.
for n,b,r in read_tsv(raw/'title.principals.tsv.gz',['tconst','ordering','nconst','category','job','characters']):
 if r['tconst'] in wanted and r['category'] in ('actor','actress'):
  principals[r['tconst']].append(r); needed_people.add(r['nconst'])
names={}
for n,b,r in read_tsv(raw/'name.basics.tsv.gz',['nconst','primaryName','birthYear','deathYear','primaryProfession','knownForTitles']):
 if r['nconst'] in needed_people:names[r['nconst']]=r
def nameset(rawstr): return {key_text(x.strip()) for x in rawstr.split(',') if x.strip()}
matched=[]
for p in chosen:
 k=candidate_title_key(p['title']); work=unique[k]; t=work['tconst']; f=p['fields']
 src_dirs=nameset(f.get('Directors',f.get('Director',''))); exact_dirs=[n for n in crew[t] if key_text(names.get(n,{}).get('primaryName','')) in src_dirs]
 src_cast=nameset(f.get('Actors','')); exact_cast=[r['nconst'] for r in principals[t] if key_text(names.get(r['nconst'],{}).get('primaryName','')) in src_cast]
 run=f.get('Run Time',''); rm=re.search(r'(\d+)\s*minutes?',run,re.I); runtime_ok=bool(rm and work['runtimeMinutes'].isdigit() and abs(int(rm.group(1))-int(work['runtimeMinutes'])) <= max(15,int(work['runtimeMinutes'])*.2))
 if exact_dirs or len(set(exact_cast))>=2:
  p['work']={'tconst':t,'title':work['primaryTitle'],'year':work['startYear']};p['matched_directors']=exact_dirs;p['matched_actors']=sorted(set(exact_cast));p['runtime_match']=runtime_ok;matched.append(p)
by_work=defaultdict(list)
for p in matched: by_work[p['work']['tconst']].append(p)
pairs=[]
for t,group in by_work.items():
 group=sorted({x['asin']:x for x in group}.values(),key=lambda x:x['asin'])
 for i,a in enumerate(group):
  for b in group[i+1:]:
   if a['format'] and b['format'] and set(a['format'])!=set(b['format']):
    pairs.append({'work':a['work'],'left':{'asin':a['asin'],'title':a['title'],'format':a['format'],'director_matches':a['matched_directors'],'actor_matches':a['matched_actors'],'line':a['line']},'right':{'asin':b['asin'],'title':b['title'],'format':b['format'],'director_matches':b['matched_directors'],'actor_matches':b['matched_actors'],'line':b['line']}})
print(json.dumps({'meta_records':meta_n,'inventory_products':len(inventory),'meta_inventory_asins':len(products),'candidate_title_keys':len(keys),'unique_movie_title_keys':len(unique),'single_movie_title_products':len(chosen),'strict_work_matched_products':len(matched),'strict_works':len(by_work),'cross_format_pairs':len(pairs),'pairs':pairs[:100],'matched_products_sample':matched[:5]},ensure_ascii=False,indent=2))

