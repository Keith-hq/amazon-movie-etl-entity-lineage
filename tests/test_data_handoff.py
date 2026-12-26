import hashlib
import json
from datetime import datetime, timezone

import pytest

from scripts.build_data_handoff import build


@pytest.fixture
def config(tmp_path):
    db, source, audit = (tmp_path / name for name in ('warehouse.sqlite', 'source.gz', 'audit.json'))
    db.write_bytes(b'database')
    source.write_bytes(b'source')
    audit.write_text('{}')
    stamp = datetime.now(timezone.utc).isoformat()
    (tmp_path / 'quality.json').write_text(json.dumps(dict(
        generated_at=stamp, db=str(db), raw_review_release_ready=True,
        independent_source_audit=dict(sha256=hashlib.sha256(audit.read_bytes()).hexdigest()),
        source_files=[dict(sha256=hashlib.sha256(source.read_bytes()).hexdigest())], counts=dict(reviews=1))))
    (tmp_path / 'verification.json').write_text(json.dumps(dict(passed=True)))
    return dict(db=str(db), source=str(source), source_audit=str(audit), reports=str(tmp_path))


def test_handoff_binds_actual_bytes_without_certifying_entity_accuracy(config):
    result = build(config)
    assert result['passed'] is True
    assert result['database']['sha256'] == hashlib.sha256(b'database').hexdigest()
    assert result['source']['sha256'] == hashlib.sha256(b'source').hexdigest()
    assert result['immutable_snapshot'] is False
    assert result['entity_accuracy_certified'] is False


def test_uncheckpointed_wal_blocks_delivery(config):
    from pathlib import Path
    Path(config['db'] + '-wal').write_bytes(b'pending writes')
    with pytest.raises(ValueError, match='uncheckpointed WAL'):
        build(config)


def test_changed_source_blocks_delivery(config):
    from pathlib import Path
    Path(config['source']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='certified source'):
        build(config)


def test_empty_wal_created_by_reader_does_not_invalidate_verified_bytes(config):
    from pathlib import Path
    Path(config['db'] + '-wal').write_bytes(b'')
    assert build(config)['passed'] is True


def test_handoff_carries_metadata_inputs_and_their_actual_hashes(config,tmp_path):
    metadata=tmp_path/'metadata.jsonl';metadata.write_bytes(b'{}\n')
    config['metadata']=str(metadata)
    result=build(config)
    assert result['metadata_and_supplemental_sources'][0]['sha256']==hashlib.sha256(b'{}\n').hexdigest()
