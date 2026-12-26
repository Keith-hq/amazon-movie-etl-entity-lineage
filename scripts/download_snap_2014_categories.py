"""Download small SNAP 2014 category metadata files with verified manifests."""
from __future__ import annotations

from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time

import requests

BASE = 'https://snap.stanford.edu/data/amazon/productGraph/categoryFiles/'
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
CATEGORIES = ('meta_Video_Games.json.gz', 'meta_Software.json.gz', 'meta_Digital_Music.json.gz')


def main():
    for name in CATEGORIES:
        target = RAW / name
        if target.exists() and Path(str(target) + '.manifest.json').exists():
            print(f'skip existing {name}', flush=True)
            continue
        url = BASE + name
        temp = target.with_suffix(target.suffix + '.part')
        started = time.time()
        with requests.get(url, stream=True, timeout=120) as response:
            response.raise_for_status()
            total = int(response.headers.get('Content-Length', 0))
            with temp.open('wb') as stream:
                for chunk in response.iter_content(1024 * 1024):
                    stream.write(chunk)
                    if temp.stat().st_size % (5 * 1024 * 1024) < 1024 * 1024:
                        print(f'{name} {temp.stat().st_size}/{total}', flush=True)
        temp.replace(target)
        digest = hashlib.sha256()
        with target.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        with gzip.open(target, 'rb') as stream:
            while stream.read(1024 * 1024):
                pass
        manifest = {'url': url, 'bytes': target.stat().st_size, 'sha256': digest.hexdigest(),
                    'gzip_crc_verified': True, 'acquired_at': datetime.now(timezone.utc).isoformat()}
        Path(str(target) + '.manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        print(f'completed {name} {target.stat().st_size} bytes in {round(time.time()-started,1)}s', flush=True)


if __name__ == '__main__':
    main()
