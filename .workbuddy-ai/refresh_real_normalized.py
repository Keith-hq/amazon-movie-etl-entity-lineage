import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from scripts.build_real_evidence import normalize_real_evidence, write_json

output = root / 'reports/real_evidence'
raw = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
validated = json.loads((output / 'explicit_product_work_links.json').read_text(encoding='utf8'))['validated_movies']
result = normalize_real_evidence(validated, raw / 'meta_Movies_and_TV.json.gz', raw, output)
summary = json.loads((output / 'summary.json').read_text(encoding='utf8'))
summary.update(result)
write_json(output / 'summary.json', summary)
print(json.dumps(result))
