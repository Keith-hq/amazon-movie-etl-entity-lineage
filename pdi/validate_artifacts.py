"""Static artifact checks. Does not claim PDI engine execution."""
from pathlib import Path
import json
import xml.etree.ElementTree as E


def validate(directory=None):
    directory = Path(directory or Path(__file__).parent)
    issues = []
    files = sorted(directory.glob("*.kjb")) + sorted(directory.glob("*.ktr"))
    if len(files) != 17:
        issues.append(f"expected 17 artifacts including the required audit transformation, found {len(files)}")
    for path in files:
        root = E.parse(path).getroot()
        if path.suffix == ".kjb":
            entries = {e.findtext("name"): e for e in root.findall("entries/entry")}
            for node in root.findall("entries/entry"):
                name, kind = node.findtext("name"), node.findtext("type")
                if kind in ("TRANS", "JOB"):
                    reference = node.findtext("filename").replace("${PROJECT_ROOT}/pdi/", "")
                    if not (directory / reference).is_file():
                        issues.append(f"{path.name}: missing referenced file {reference}")
                if kind in ("TRANS", "JOB", "SHELL") and name != "FAIL":
                    false_hops = [h for h in root.findall("hops/hop") if h.findtext("from") == name and h.findtext("evaluation") == "N" and h.findtext("unconditional") == "N" and h.findtext("to") == "FAIL"]
                    if len(false_hops) != 1:
                        issues.append(f"{path.name}: {name} needs one explicit false -> FAIL hop")
            for hop in root.findall("hops/hop"):
                if hop.findtext("from") not in entries or hop.findtext("to") not in entries:
                    issues.append(f"{path.name}: dangling job hop")
        else:
            steps = {s.findtext("name"): s for s in root.findall("step")}
            process = [s for s in steps.values() if s.findtext("type") == "ExecProcess"]
            if len(process) != 1 or process[0].findtext("failwhennotsuccess") != "Y" or process[0].findtext("argumentsInFields") != "Y":
                issues.append(f"{path.name}: missing process exit-code / argument-array safeguards")
            for hop in root.findall("order/hop"):
                if hop.findtext("from") not in steps or hop.findtext("to") not in steps:
                    issues.append(f"{path.name}: dangling transformation hop")
    return {"check_type": "static_xml_and_dependency_check", "artifacts": len(files), "passed": not issues, "issues": issues, "pdi_runtime_execution": "not_tested_by_this_check"}


if __name__ == "__main__":
    result = validate()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
