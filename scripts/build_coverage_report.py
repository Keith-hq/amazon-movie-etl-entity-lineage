"""Record current production field coverage without modifying the warehouse."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amazon_etl.coverage import coverage
from amazon_etl.quality import write_json

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config/local.example.json')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))
    result = coverage(config['db'])
    output = Path(config['reports']) / 'coverage.json'
    write_json(output, result)
    print(json.dumps(dict(output=str(output), identified_works=result['identified_works'])))
