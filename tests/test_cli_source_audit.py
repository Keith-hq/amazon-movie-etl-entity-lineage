import gzip
import json
from pathlib import Path

from amazon_etl.__main__ import main


def test_source_audit_cli_accepts_source_and_output_without_database(tmp_path: Path, capsys):
    source = tmp_path / "sample.txt.gz"
    source.write_bytes(gzip.compress(
        b"product/productId: B000000001\nreview/userId: U1\nreview/profileName: Name\n"
        b"review/helpfulness: 0/0\nreview/score: 5.0\nreview/time: 1000000000\n"
        b"review/summary: Summary\nreview/text: Text\n\n",
        mtime=0,
    ))
    output = tmp_path / "source_audit.json"

    # One fixture record is deliberately not the complete official corpus, so
    # the audit command should write its useful evidence and return the
    # non-certifying exit code. The command itself must not require a DB.
    assert main(["source-audit", "--source", str(source), "--output", str(output)]) == 2
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["counts"]["reviews"] == 1
    assert report["certification_ready"] is False
    assert json.loads(capsys.readouterr().out)["certification_ready"] is False
