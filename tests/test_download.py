from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import threading
import hashlib
import json
import pytest
from amazon_etl.download import download

PAYLOAD=bytes(range(256))*2048

@contextmanager
def server(ignore_range=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_HEAD(self):
            self.send_response(200);self.send_header('Content-Length',str(len(PAYLOAD)))
            self.send_header('ETag','"fixture-v1"');self.end_headers()
        def do_GET(self):
            start,end=map(int,self.headers['Range'].split('=')[1].split('-'))
            if ignore_range:
                self.send_response(200);body=PAYLOAD
            else:
                self.send_response(206);self.send_header('Content-Range',f'bytes {start}-{end}/{len(PAYLOAD)}');body=PAYLOAD[start:end+1]
            self.send_header('Content-Length',str(len(body)));self.send_header('ETag','"fixture-v1"');self.end_headers()
            self.wfile.write(body)
    instance=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    worker=threading.Thread(target=instance.serve_forever,daemon=True);worker.start()
    try:yield f'http://127.0.0.1:{instance.server_port}/payload'
    finally:instance.shutdown();worker.join();instance.server_close()

def test_range_assembly_and_verified_idempotent_resume(tmp_path):
    target=tmp_path/'download.bin'
    with server() as url:
        result=download(url,target,workers=2,chunk_size=65536)
        assert target.read_bytes()==PAYLOAD
        assert result['sha256']==hashlib.sha256(PAYLOAD).hexdigest()
        assert download(url,target,workers=2,chunk_size=65536)==result
        target.write_bytes(b'corrupted')
        with pytest.raises(ValueError,match='integrity'):download(url,target,workers=2,chunk_size=65536)

def test_server_ignoring_range_cannot_publish_file(tmp_path):
    target=tmp_path/'download.bin'
    with server(ignore_range=True) as url:
        with pytest.raises(ValueError,match='range'):download(url,target,workers=2,chunk_size=65536)
    assert not target.exists()

def test_changed_source_identity_is_not_combined(tmp_path):
    target=tmp_path/'download.bin'
    with server() as url:
        download(url,target,workers=2,chunk_size=65536)
        path=tmp_path/'download.bin.chunks/manifest.json'
        manifest=json.loads(path.read_text());manifest['etag']='different';path.write_text(json.dumps(manifest))
        with pytest.raises(ValueError,match='identity changed'):download(url,target,workers=2,chunk_size=65536)
