"""Download the public Movies and TV reviews with verified resumable ranges."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import time
import urllib.request

URL = 'https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/review_categories/Movies_and_TV.jsonl.gz'
OUTPUT = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/reviews_Movies_and_TV_2023.jsonl.gz')
CHUNK = 16 * 1024 * 1024


def main():
    if OUTPUT.exists():
        raise FileExistsError(OUTPUT)
    with urllib.request.urlopen(urllib.request.Request(URL, method='HEAD', headers={'Accept-Encoding': 'identity'}), timeout=90) as response:
        size = int(response.headers['Content-Length'])
        etag = response.headers['ETag']
        modified = response.headers.get('Last-Modified')
    directory = Path(str(OUTPUT) + '.chunks')
    directory.mkdir(exist_ok=True)
    state = directory / 'source.json'
    identity = {'url': URL, 'bytes': size, 'etag': etag, 'chunk_size': CHUNK}
    if state.exists():
        if json.loads(state.read_text(encoding='utf-8')) != identity:
            raise ValueError('Existing chunks belong to a different source')
    else:
        if any(directory.iterdir()):
            raise ValueError('Cannot trust existing chunks without source identity')
        state.write_text(json.dumps(identity), encoding='utf-8')
    ranges = [(i, i * CHUNK, min((i + 1) * CHUNK, size) - 1) for i in range((size + CHUNK - 1) // CHUNK)]

    def fetch(item):
        index, start, end = item
        part = directory / f'{index:05d}.bin'
        if part.exists():
            if part.stat().st_size != end - start + 1:
                raise ValueError(f'Invalid existing chunk {part}')
            return part
        request = urllib.request.Request(URL, headers={'Range': f'bytes={start}-{end}', 'If-Range': etag, 'Accept-Encoding': 'identity'})
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=900) as response:
                    expected = f'bytes {start}-{end}/{size}'
                    if response.status != 206 or response.headers.get('Content-Range') != expected or response.headers.get('ETag') != etag:
                        raise ValueError(f'Unexpected response for {expected}')
                    data = response.read()
                if len(data) != end - start + 1:
                    raise ValueError(f'Truncated range {start}-{end}')
                with part.open('xb') as stream:
                    stream.write(data)
                print(f'completed chunk {index + 1}/{len(ranges)}', flush=True)
                return part
            except (OSError, ValueError):
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    with ThreadPoolExecutor(max_workers=6) as executor:
        parts = list(executor.map(fetch, ranges))
    staging = Path(str(OUTPUT) + '.assembling')
    if staging.exists():
        raise FileExistsError(staging)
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
    manifest = {**identity, 'last_modified': modified, 'sha256': digest, 'gzip_crc_verified': True,
                'acquired_at': datetime.now(timezone.utc).isoformat()}
    Path(str(OUTPUT) + '.manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
