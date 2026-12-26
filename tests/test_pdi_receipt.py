import argparse
from pathlib import Path

from amazon_etl import __main__ as cli


def test_logical_stage_reuse_requires_unchanged_database_and_inputs(tmp_path,monkeypatch):
    db=tmp_path/'db';db.write_bytes(b'database')
    source=tmp_path/'input.jsonl';source.write_text('{}\n',encoding='utf8')
    calls=[]
    def integrate(*args):
        calls.append(args)
        db.write_bytes(db.read_bytes()+b'.')
        return dict(quarantined_count=0,inserted_count=0,updated_count=0,merged_count=0)
    monkeypatch.setattr(cli,'init',lambda p:None)
    monkeypatch.setattr(cli,'integrate_batches',integrate)
    args=argparse.Namespace(db=str(db),input=str(source),output=str(tmp_path),name='T04')
    cli.stage_command(args)
    args.name='T05'
    assert cli.stage_command(args)['completed_by']=='T04'
    assert len(calls)==1
    source.write_text('{"changed":true}\n',encoding='utf8')
    args.name='T06';cli.stage_command(args)
    assert len(calls)==2
    db.write_bytes(db.read_bytes()+b'external write')
    args.name='T07';cli.stage_command(args)
    assert len(calls)==3
