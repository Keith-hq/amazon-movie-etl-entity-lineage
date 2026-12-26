"""Resumable HTTP range download with strict transport and assembly checks.

Completed chunks are immutable. Range and ETag checks prevent combining different
versions or silently accepting a server that ignored the Range header.
"""
from __future__ import annotations
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url, output, workers=4, chunk_size=32*1024*1024):
    if not 1 <= workers <= 8 or chunk_size < 1024:
        raise ValueError("workers must be 1..8 and chunk_size >= 1024")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "AmazonMovieETL/1.0 academic data download", "Accept-Encoding": "identity"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="HEAD"), timeout=60) as r:
        size = int(r.headers["Content-Length"])
        etag = r.headers.get("ETag")
        modified = r.headers.get("Last-Modified")
    chunks = Path(str(output) + ".chunks")
    chunks.mkdir(exist_ok=True)
    manifest_path = chunks / "manifest.json"
    identity = {"url": url, "bytes": size, "etag": etag, "last_modified": modified, "chunk_size": chunk_size}
    if manifest_path.exists():
        if json.loads(manifest_path.read_text(encoding="utf-8")) != identity:
            raise ValueError("Source identity changed; refusing to mix download versions")
    else:
        manifest_path.write_text(json.dumps(identity, indent=2), encoding="utf-8")
    final_manifest = Path(str(output) + ".manifest.json")
    if output.exists():
        if not final_manifest.exists():
            raise ValueError("Existing output lacks a verified manifest; refusing overwrite")
        previous = json.loads(final_manifest.read_text(encoding="utf-8"))
        if any(previous.get(k) != v for k, v in identity.items()):
            raise ValueError("Existing output belongs to another source version")
        if output.stat().st_size != size or sha256_file(output) != previous["sha256"]:
            raise ValueError("Existing output failed integrity verification")
        return previous
    lock = threading.Lock()
    done = 0
    started = time.monotonic()
    def fetch(index):
        nonlocal done
        start = index * chunk_size
        end = min(size-1, start+chunk_size-1)
        target = chunks / f"{index:05d}.bin"
        expected = end-start+1
        checksum = target.with_suffix(".sha256")
        valid = target.exists() and target.stat().st_size == expected and checksum.exists()
        if valid:
            valid = sha256_file(target) == checksum.read_text().strip()
        if not valid:
            temp = target.with_suffix(".part")
            for attempt in range(5):
                try:
                    request_headers = dict(headers, Range=f"bytes={start}-{end}")
                    if etag:
                        request_headers["If-Range"] = etag
                    curl = shutil.which("curl.exe") if os.name == "nt" else None
                    if curl:
                        header_file = temp.with_suffix(".headers")
                        command = [curl, "--silent", "--show-error", "--location", "--fail", "--max-time", "1800",
                                   "--connect-timeout", "60", "--dump-header", str(header_file), "--output", str(temp)]
                        for key, value in request_headers.items():
                            command += ["--header", f"{key}: {value}"]
                        subprocess.run(command + [url], check=True, capture_output=True)
                        received = header_file.read_text(encoding="iso-8859-1")
                        responses = [part for part in received.replace("\r\n", "\n").split("\n\n") if part.startswith("HTTP/")]
                        status_line, *lines = responses[-1].splitlines()
                        received_headers = {k.lower(): v.strip() for line in lines if ":" in line for k,v in [line.split(":",1)]}
                        if status_line.split()[1] != "206" or received_headers.get("content-range") != f"bytes {start}-{end}/{size}":
                            raise ValueError("Server ignored or changed requested range")
                        if etag and received_headers.get("etag") != etag:
                            raise ValueError("Source ETag changed during download")
                        if temp.stat().st_size != expected:
                            raise ValueError("Incomplete range")
                        temp.replace(target)
                        checksum.write_text(sha256_file(target), encoding="ascii")
                        break
                    with urllib.request.urlopen(urllib.request.Request(url, headers=request_headers), timeout=90) as response:
                        if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
                            raise ValueError("Server ignored or changed requested range")
                        if etag and response.headers.get("ETag") != etag:
                            raise ValueError("Source ETag changed during download")
                        written = 0
                        digest = hashlib.sha256()
                        with open(temp, "wb") as stream:
                            while block := response.read(256*1024):
                                written += len(block)
                                if written > expected:
                                    raise ValueError("Response exceeds requested range")
                                stream.write(block)
                                digest.update(block)
                            stream.flush()
                            os.fsync(stream.fileno())
                        if written != expected:
                            raise ValueError("Incomplete range")
                    temp.replace(target)
                    checksum.write_text(digest.hexdigest(), encoding="ascii")
                    break
                except ValueError:
                    raise
                except Exception:
                    if attempt == 4:
                        raise
                    time.sleep(min(2**attempt, 16))
        with lock:
            done += expected
            print(json.dumps({"event":"download_progress", "bytes":done, "total":size,
                              "percent":round(done/size*100,2), "elapsed_s":round(time.monotonic()-started,1)}), flush=True)
        return target
    count = (size+chunk_size-1)//chunk_size
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        paths = list(executor.map(fetch, range(count)))
    assembly = Path(str(output) + ".assembling")
    with open(assembly, "wb") as stream:
        for path in paths:
            with open(path, "rb") as source:
                shutil.copyfileobj(source, stream, 4*1024*1024)
        stream.flush()
        os.fsync(stream.fileno())
    if assembly.stat().st_size != size:
        raise ValueError("Assembled size mismatch")
    result = dict(identity, sha256=sha256_file(assembly), acquired_at=datetime.now(timezone.utc).isoformat(),
                  integrity="HTTP size/range/ETag and local SHA256 verified; gzip CRC pending ingestion")
    assembly.replace(output)
    final_manifest.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("output")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    print(json.dumps(download(args.url, args.output, workers=args.workers), indent=2))
