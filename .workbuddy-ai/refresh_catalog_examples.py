import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from scripts.build_catalog_evidence import export_examples, write_json

output = root / 'reports/catalog_evidence'
accepted = json.loads((output / 'accepted_products.json').read_text(encoding='utf8'))
summary = json.loads((output / 'summary.json').read_text(encoding='utf8'))
summary.update(export_examples(accepted, output))
write_json(output / 'summary.json', summary)
print(json.dumps(summary))
