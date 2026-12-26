import hashlib
import json

import pytest

from pdi import build_artifacts


@pytest.fixture
def recorded_runtime(tmp_path, monkeypatch):
    pdi_root = tmp_path / "pdi"
    pdi_root.mkdir()
    monkeypatch.setattr(build_artifacts, "ROOT", pdi_root)
    names = {f"pdi/{name}.ktr" for name in build_artifacts.STAGES}
    names |= {f"pdi/J0{i}.kjb" for i in range(4)}
    names |= {"pdi/invoke_stage.ps1", "scripts/invoke_pdi.ps1", "scripts/run_pdi.ps1", "scripts/verify_pdi_runtime.ps1"}
    hashes = {}
    for name in names:
        artifact = tmp_path / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(name, encoding="utf-8")
        hashes[name] = hashlib.sha256(artifact.read_bytes()).hexdigest()
    evidence = {
        "passed": True, "pdi_version": "9.4.0.0-343",
        "scope": "isolated_synthetic_sample_no_network_crawl",
        "checks": [{"passed": True}], "artifact_sha256": hashes,
    }
    report = tmp_path / "reports/pdi/runtime_validation.json"
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps(evidence), encoding="utf-8")
    return tmp_path, report, evidence


def test_matching_engine_evidence_is_retained(recorded_runtime):
    _, _, evidence = recorded_runtime
    assert build_artifacts.runtime_evidence() == evidence


def test_changed_adapter_invalidates_runtime_claim(recorded_runtime):
    root, _, _ = recorded_runtime
    (root / "pdi/invoke_stage.ps1").write_text("changed", encoding="utf-8")
    assert build_artifacts.runtime_evidence() == {}


@pytest.mark.parametrize("alteration", ["missing_hash", "failed_check", "wrong_engine", "invalid_json"])
def test_incomplete_or_failed_evidence_cannot_certify_runtime(recorded_runtime, alteration):
    _, report, evidence = recorded_runtime
    if alteration == "missing_hash":
        evidence["artifact_sha256"].pop("scripts/run_pdi.ps1")
    elif alteration == "failed_check":
        evidence["checks"][0]["passed"] = False
    elif alteration == "wrong_engine":
        evidence["pdi_version"] = "8.3"
    if alteration == "invalid_json":
        report.write_text("{", encoding="utf-8")
    else:
        report.write_text(json.dumps(evidence), encoding="utf-8")
    assert build_artifacts.runtime_evidence() == {}


def test_production_claim_rejects_changed_database_or_missing_full_checks(tmp_path,monkeypatch):
    root=tmp_path/'pdi';root.mkdir();monkeypatch.setattr(build_artifacts,'ROOT',root)
    artifact=root/'J00.kjb';artifact.write_text('test-only artifact',encoding='utf8')
    log=tmp_path/'job.log';log.write_text('test-only successful run',encoding='utf8')
    db=tmp_path/'fixture.db';db.write_bytes(b'test-only fixture')
    st=db.stat();report=tmp_path/'reports/closure_20261107/production_runtime.json';report.parent.mkdir(parents=True)
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    record=dict(passed=True,full_production_pipeline_executed=True,pdi_version='9.4.0.0-343',
        checks={k:True for k in ('source_census','full_sqlite_integrity','raw_roundtrip','entity_structure','queries','offline_flow')},
        artifact_sha256={'pdi/J00.kjb':digest(artifact)},kitchen_log=str(log),kitchen_log_sha256=digest(log),
        database=dict(path=str(db),bytes=st.st_size,mtime_ns=st.st_mtime_ns))
    report.write_text(json.dumps(record),encoding='utf8')
    assert build_artifacts.production_evidence()==record
    record['checks'].pop('full_sqlite_integrity');report.write_text(json.dumps(record),encoding='utf8')
    assert build_artifacts.production_evidence()=={}
    record['checks']['full_sqlite_integrity']=True;report.write_text(json.dumps(record),encoding='utf8')
    db.write_bytes(b'changed after acceptance')
    assert build_artifacts.production_evidence()=={}
