import json,re,unicodedata
x=json.load(open('.workbuddy-ai/probe_principals.out',encoding='utf8'))['variants']
def norm(s):
 s=unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().casefold();return re.sub(r'[^a-z0-9]+',' ',s).strip()
def edit(a,b):
 d=list(range(len(b)+1))
 for i,ca in enumerate(a,1):
  nd=[i]
  for j,cb in enumerate(b,1): nd.append(min(nd[-1]+1,d[j]+1,d[j-1]+(ca!=cb)))
  d=nd
 return d[-1]
def ok(s,c):
 a,b=norm(s).split(),norm(c).split()
 if set(a)==set(b): return True,'token_permutation'
 if set(a)<set(b) and len(set(a))>=2: return True,'token_subset'
 # same token sequence except one spelling edit
 if len(a)==len(b) and sum(x!=y for x,y in zip(a,b))==1:
  idx=next(i for i,(x,y) in enumerate(zip(a,b)) if x!=y)
  if edit(a[idx],b[idx])<=2:return True,'token_spelling'
 return False,''
for r in x:
 yes,kind=ok(r['source_name'],r['canonical_name'])
 if yes: print(kind, r['product'],r['field'],r['source_name'],'=>',r['canonical_name'],r['nconst'])
