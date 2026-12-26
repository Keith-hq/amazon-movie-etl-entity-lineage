"""Download the public SNAP historical metadata using checked HTTP ranges."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request

URL = 'https://snap.stanford.edu/data/bigdata/amazon/amazon-meta.txt.gz'
OUTPUT = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/amazon-meta-2006.txt.gz')
CHUNK = 8 * 1024 * 1024


def main():
    if OUTPUT.exists():
        raise FileExistsError(OUTPUT)
    request = urllib.request.Request(URL, method='HEAD', headers={'Accept-Encoding': 'identity'})
    with urllib.request.urlopen(request, timeout=60) as response:
        size = int(response.headers['Content-Length'])
        etag = response.headers['ETag']
        modified = response.headers.get('Last-Modified')
    directory = Path(str(OUTPUT) + '.chunks')
    directory.mkdir(exist_ok=True)
    ranges = [(i, i * CHUNK, min((i + 1) * CHUNK, size) - 1) for i in range((size + CHUNK - 1) // CHUNK)]

    def fetch(item):
        index, start, end = item
        part = directory / f'{index:05d}.bin'
        if part.exists() and part.stat().st_size == end - start + 1:
            return part
        request = urllib.request.Request(URL, headers={'Range': f'bytes={start}-{end}', 'If-Range': etag,
                                                       'Accept-Encoding': 'identity'})
        with urllib.request.urlopen(request, timeout=900) as response:
            expected = f'bytes {start}-{end}/{size}'
            if response.status != 206 or response.headers.get('Content-Range') != expected or response.headers.get('ETag') != etag:
                raise ValueError(f'Unexpected HTTP range response for {expected}')
            data = response.read()
        if len(data) != end - start + 1:
            raise ValueError(f'Truncated range {start}-{end}')
        with part.open('xb') as stream:
            stream.write(data)
        print(f'completed {index + 1}/{len(ranges)}', flush=True)
        return part

    with ThreadPoolExecutor(max_workers=4) as executor:
        parts = list(executor.map(fetch, ranges))
    staging = Path(str(OUTPUT) + '.assembling')
    with staging.open('xb') as dest:
        for part in parts:
            with part.open('rb') as source:
                shutil.copyfileobj(source, dest)
    if staging.stat().st_size != size:
        raise ValueError('Unexpected assembled size')
    with staging.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    with gzip.open(staging, 'rb') as stream:
        while stream.read(1024 * 1024):
            pass
    staging.rename(OUTPUT)
    manifest = {'url': URL, 'bytes': size, 'etag': etag, 'last_modified': modified, 'sha256': digest,
                'gzip_crc_verified': True, 'acquired_at': datetime.now(timezone.utc).isoformat()}
    Path(str(OUTPUT) + '.manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
