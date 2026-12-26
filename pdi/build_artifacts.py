"""Generate the reviewable PDI 9.4 job/step XML from one explicit mapping.

Only Python logic is executed by the adapter transformations. These are not a
claim that matching/cleaning has been reimplemented with native PDI steps.
"""
from pathlib import Path
import hashlib
import json
import xml.etree.ElementTree as E

ROOT = Path(__file__).resolve().parent
PARAMETERS = {
    "PROJECT_ROOT": "", "PYTHON_EXE": "", "POWERSHELL_EXE": "powershell.exe",
    "DB_PATH": "", "SOURCE_PATH": "", "SNAPSHOT_DIR": "", "METADATA_PATH": "",
    "REPORT_DIR": "", "CRAWL_LIMIT": "100",
}
STAGES = {
    "AUDIT": "独立全源统计审计与gzip校验",
    "T01": "评论流式解析、校验与隔离", "T02": "全量产品采集清单核对",
    "T03": "产品页面证据导出", "T04": "页面六类分类核对",
    "T05": "电影标准化与候选生成", "T06": "电影合并决策",
    "T07": "人物归一与消歧", "T08": "上映信息候选",
    "T09": "冲突处理与字段择优", "T10": "评论清洗与逻辑去重",
    "T11": "字段级血缘完整性核对", "T12": "质量检查与统计",
}


def tag(parent, name, value=""):
    node = E.SubElement(parent, name)
    node.text = str(value)
    return node


def parameters(parent):
    params = tag(parent, "parameters")
    for name, default in PARAMETERS.items():
        param = tag(params, "parameter")
        tag(param, "name", name)
        tag(param, "default_value", default)
        tag(param, "description", "Required absolute path" if default == "" else "Execution setting")


def write_xml(path, node):
    E.indent(node, space="  ")
    E.ElementTree(node).write(path, encoding="UTF-8", xml_declaration=True)


def step(parent, name, kind, x):
    node = tag(parent, "step")
    for key, value in {"name": name, "type": kind, "description": "Python adapter; see manifest.json", "distribute": "Y", "copies": 1}.items():
        tag(node, key, value)
    part = tag(node, "partitioning")
    tag(part, "method", "none")
    tag(part, "schema_name")
    gui = tag(node, "GUI")
    tag(gui, "xloc", x)
    tag(gui, "yloc", 120)
    tag(gui, "draw", "Y")
    return node


def adapter_arguments(stage):
    result = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "${PROJECT_ROOT}/pdi/invoke_stage.ps1", "-Stage", stage]
    for name, flag in [("PROJECT_ROOT", "ProjectRoot"), ("PYTHON_EXE", "PythonExe"), ("DB_PATH", "DbPath"), ("SOURCE_PATH", "SourcePath"), ("SNAPSHOT_DIR", "SnapshotDir"), ("METADATA_PATH", "MetadataPath"), ("REPORT_DIR", "ReportDir"), ("CRAWL_LIMIT", "CrawlLimit")]:
        result.extend(["-" + flag, "${" + name + "}"])
    return result


def make_transformation(name, description):
    root = E.Element("transformation")
    info = tag(root, "info")
    for key, value in {"name": name, "description": description, "extended_description": "Adapter invokes the versioned Python stage with a single control row; no full dataset is cached in PDI", "trans_version": "1.0.0", "trans_type": "Normal", "directory": "/", "size_rowset": 1000, "sleep_time_empty": 50, "sleep_time_full": 50, "unique_connections": "N", "feedback_shown": "Y", "feedback_size": 50000, "using_thread_priorities": "N"}.items():
        tag(info, key, value)
    parameters(info)
    tag(root, "notepads")
    order = tag(root, "order")
    for source, dest in [("Resolve parameters", "Execute Python stage"), ("Execute Python stage", "Stage completed")]:
        hop = tag(order, "hop")
        tag(hop, "from", source)
        tag(hop, "to", dest)
        tag(hop, "enabled", "Y")
    getter = step(root, "Resolve parameters", "GetVariable", 100)
    fields = tag(getter, "fields")
    variables = [("process", "${POWERSHELL_EXE}")] + [(f"arg{i}", value) for i, value in enumerate(adapter_arguments(name))]
    for field_name, variable in variables:
        field = tag(fields, "field")
        for key, value in {"name": field_name, "variable": variable, "type": "String", "format": "", "currency": "", "decimal": "", "group": "", "length": -1, "precision": -1, "trim_type": "none"}.items():
            tag(field, key, value)
    execute = step(root, "Execute Python stage", "ExecProcess", 340)
    for key, value in {"processfield": "process", "resultfieldname": "stdout", "errorfieldname": "stderr", "exitvaluefieldname": "exit_code", "failwhennotsuccess": "Y", "outputlinedelimiter": "\n", "argumentsInFields": "Y"}.items():
        tag(execute, key, value)
    arguments = tag(execute, "argumentFields")
    for i in range(len(variables) - 1):
        argument = tag(arguments, "argumentField")
        tag(argument, "argumentFieldName", f"arg{i}")
    step(root, "Stage completed", "Dummy", 580)
    tag(root, "step_error_handling")
    tag(root, "slave-step-copy-partition-distribution")
    tag(root, "slave_transformation", "N")
    write_xml(ROOT / f"{name}.ktr", root)


def entry(parent, name, kind, x):
    node = tag(parent, "entry")
    for key, value in {"name": name, "description": "", "type": kind, "parallel": "N", "draw": "Y", "nr": 0, "xloc": x, "yloc": 120}.items():
        tag(node, key, value)
    return node


def call_entry(parent, name, kind, x):
    if kind == "SHELL":
        node = entry(parent, name, "SHELL", x)
        for key, value in {"filename": "${POWERSHELL_EXE}", "work_directory": "${PROJECT_ROOT}", "arg_from_previous": "N", "exec_per_row": "N", "set_logfile": "N", "set_append_logfile": "N", "add_date": "N", "add_time": "N", "logfile": "", "logext": "log", "loglevel": "Basic", "insertScript": "N", "script": ""}.items():
            tag(node, key, value)
        for i, value in enumerate(adapter_arguments(name)):
            tag(node, "argument" + str(i), value)
    else:
        node = entry(parent, name, kind, x)
        extension = ".ktr" if kind == "TRANS" else ".kjb"
        for key, value in {"specification_method": "filename", "filename": "${PROJECT_ROOT}/pdi/" + name + extension, "arg_from_previous": "N", "params_from_previous": "N", "exec_per_row": "N", "clear_rows": "Y", "clear_files": "Y", "set_logfile": "N", "set_append_logfile": "N", "add_date": "N", "add_time": "N", "loglevel": "Basic", "wait_until_finished": "Y", "follow_abort_remote": "N", "create_parent_folder": "N", "cluster": "N", "run_configuration": "Pentaho local", "logging_remote_work": "N", "suppress_result_data": "N"}.items():
            tag(node, key, value)
        params = tag(node, "parameters")
        tag(params, "pass_all_parameters", "Y")
        for name in PARAMETERS:
            param = tag(params, "parameter")
            tag(param, "name", name)
            tag(param, "stream_name")
            tag(param, "value", "${" + name + "}")
    return node


def make_job(name, stages):
    root = E.Element("job")
    for key, value in {"name": name, "description": "Serial workflow; every false result routes to FAIL", "job_version": "1.0.0", "directory": "/"}.items():
        tag(root, key, value)
    parameters(root)
    entries = tag(root, "entries")
    start = entry(entries, "START", "SPECIAL", 60)
    for key, value in {"start": "Y", "dummy": "N", "repeat": "N", "schedulerType": 0, "intervalSeconds": 0, "intervalMinutes": 60, "hour": 12, "minutes": 0, "weekDay": 1, "DayOfMonth": 1}.items():
        tag(start, key, value)
    for i, (stage, kind) in enumerate(stages):
        call_entry(entries, stage, kind, 230 + 170 * i)
    call_entry(entries, "FAIL", "SHELL", 230)
    entries[-1].find("yloc").text = "320"
    entry(entries, "SUCCESS", "SUCCESS", 230 + 170 * len(stages))
    hops = tag(root, "hops")
    def hop(source, dest, success=True, unconditional=False):
        node = tag(hops, "hop")
        for key, value in {"from": source, "to": dest, "from_nr": 0, "to_nr": 0, "enabled": "Y", "evaluation": "Y" if success else "N", "unconditional": "Y" if unconditional else "N"}.items():
            tag(node, key, value)
    hop("START", stages[0][0], unconditional=True)
    for i, (stage, _) in enumerate(stages):
        hop(stage, stages[i + 1][0] if i + 1 < len(stages) else "SUCCESS")
        hop(stage, "FAIL", success=False)
    tag(root, "notepads")
    write_xml(ROOT / f"{name}.kjb", root)


def runtime_evidence():
    """Accept recorded engine checks only while their executable artifacts match."""
    path = ROOT.parent / "reports/closure_20261107/pdi_smoke.json"
    if not path.is_file():path=ROOT.parent/"reports/pdi/runtime_validation.json"
    if not path.is_file():
        return {}
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    hashes = result.get("artifact_sha256", {})
    required_files = {f"pdi/{name}.ktr" for name in STAGES} | {
        f"pdi/J0{i}.kjb" for i in range(4)
    } | {"pdi/invoke_stage.ps1", "scripts/invoke_pdi.ps1", "scripts/run_pdi.ps1", "scripts/verify_pdi_runtime.ps1"}
    if (result.get("passed") is not True or set(hashes) != required_files
            or result.get("pdi_version") != "9.4.0.0-343"
            or result.get("scope") != "isolated_synthetic_sample_no_network_crawl"
            or not result.get("checks") or not all(c.get("passed") is True for c in result["checks"])):
        return {}
    for name, expected in hashes.items():
        artifact = ROOT.parent / name
        if not artifact.is_file() or hashlib.sha256(artifact.read_bytes()).hexdigest() != expected:
            return {}
    return result


def production_evidence():
    """Keep full-corpus claims separate from isolated engine smoke evidence."""
    path=ROOT.parent/'reports/closure_20261107/production_runtime.json'
    try:
        result=json.loads(path.read_text(encoding='utf-8-sig'))
        if (result.get('passed') is not True or result.get('full_production_pipeline_executed') is not True
                or result.get('pdi_version')!='9.4.0.0-343'):
            return {}
        required_checks={'source_census','full_sqlite_integrity','raw_roundtrip','entity_structure','queries','offline_flow'}
        if (not result.get('artifact_sha256') or not required_checks.issubset(result.get('checks',{}))
                or not all(result['checks'][k] is True for k in required_checks)):
            return {}
        for name,expected in result['artifact_sha256'].items():
            p=ROOT.parent/name
            if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:return {}
        log=Path(result['kitchen_log'])
        if hashlib.sha256(log.read_bytes()).hexdigest()!=result['kitchen_log_sha256']:return {}
        db=result['database'];st=Path(db['path']).stat()
        if (st.st_size,st.st_mtime_ns)!=(db['bytes'],db['mtime_ns']):return {}
        return result
    except (OSError,ValueError,KeyError,TypeError):
        return {}


def main():
    for stage, description in STAGES.items():
        make_transformation(stage, description)
    make_job("J01", [("AUDIT", "SHELL"), ("T01", "TRANS"), ("T02", "TRANS")])
    make_job("J02", [("CRAWL", "SHELL"), ("T03", "TRANS"), ("T04", "TRANS")])
    make_job("J03", [("VERIFY", "SHELL")])
    make_job("J00", [("INIT", "SHELL"), ("J01", "JOB"), ("J02", "JOB")] + [(f"T{i:02d}", "TRANS") for i in range(5, 13)] + [("SUPPLEMENT", "SHELL"), ("SNAP2006", "SHELL"), ("REVIEWPARENT", "SHELL"), ("J03", "JOB")])
    write_manifest()


def write_manifest():
    """Refresh evidence flags without regenerating executed XML artifacts."""
    manifest = {"artifact_version": "1.0.0", "target_pdi": "9.4", "platform": "Windows PowerShell", "design": "PDI orchestration with explicit Python CLI adapter transformations", "pdi_runtime_verified": False, "runtime_verification_reason": "PDI/Java unavailable at artifact generation; XML structural checks alone do not prove Kitchen/Pan execution", "common_parameters": list(PARAMETERS), "transformations": {k: {"description": v, "command": "python -m amazon_etl source-audit --source SOURCE_PATH --output REPORT_DIR/source_audit.json" if k == "AUDIT" else "python -m amazon_etl stage --name " + k, "implementation": "versioned Python adapter"} for k, v in STAGES.items()}, "jobs": {"J00": "INIT -> J01 -> J02 -> T05..T12 -> J03", "J01": "AUDIT -> T01 -> T02", "J02": "CRAWL (bounded Scrapy CLI) -> T03 -> T04", "J03": "VERIFY CLI with census SHA/count and full warehouse checks"}, "failure_control": "ExecProcess.failwhennotsuccess=Y; each JOB/TRANS/SHELL entry has false hop to nonzero FAIL shell", "official_xml_references": ["https://github.com/pentaho/pentaho-kettle/tree/9.4/engine/src/main/java/org/pentaho/di/trans/steps/execprocess", "https://github.com/pentaho/pentaho-kettle/tree/9.4/engine/src/main/java/org/pentaho/di/trans/steps/getvariable", "https://github.com/pentaho/pentaho-kettle/tree/9.4/engine/src/main/java/org/pentaho/di/job/entries/shell", "https://github.com/pentaho/pentaho-kettle/tree/9.4/engine/src/main/java/org/pentaho/di/job/entries/trans"]}
    evidence = runtime_evidence()
    if evidence:
        manifest.update(pdi_runtime_verified=True,
                        runtime_verification_reason="PDI 9.4 Pan/Kitchen executed isolated sample and expected failure cases; this is not full production execution",
                        runtime_verification_report=("reports/closure_20261107/pdi_smoke.json" if (ROOT.parent/"reports/closure_20261107/pdi_smoke.json").is_file() else "reports/pdi/runtime_validation.json"),
                        runtime_installation_report="reports/pdi/installation_provenance.json",
                        runtime_verified_scope=evidence["scope"],
                        runtime_pdi_version=evidence["pdi_version"],
                        full_production_pipeline_executed=False)
    else:
        manifest["runtime_verification_reason"] = "No passing runtime evidence matches all current executable artifacts; XML structural checks alone do not prove Kitchen/Pan execution"
    production=production_evidence()
    if production:
        manifest.update(full_production_pipeline_executed=True,
            production_runtime_report='reports/closure_20261107/production_runtime.json',
            full_production_execution_mode=production['execution_mode'],
            production_acquisition_scope='Complete per-product inventory disposition; deferred URLs were not requested.',
            runtime_verification_reason='Pan/Kitchen smoke checks plus a completed seeded full-corpus J00 production run; see separate evidence reports.')
    manifest['jobs']['J00']='INIT -> J01 -> J02 -> T05..T12 -> SUPPLEMENT -> SNAP2006 -> REVIEWPARENT -> J03'
    manifest['jobs']['SUPPLEMENT']='Transactional, source-hash checked import of parent-level candidates, IMDb credit evidence and edition review. No unverified product-work mapping is promoted.'
    manifest['jobs']['SNAP2006']='Transactional import of source-hash checked historical SNAP product records for the previously uncovered inventory; product-work identities remain unresolved.'
    manifest['jobs']['REVIEWPARENT']='Transactional import of source-hash checked review-to-parent relationships and parent metadata. Relationships are candidates, not confirmed product editions or works.'
    manifest['jobs']['J02']='CRAWL (full inventory disposition, bounded Scrapy requests) -> T03 -> T04'
    (ROOT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
