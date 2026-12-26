import json

import pytest

from scripts.verify_pdi_production import run


def test_final_gate_rejects_a_success_report_for_another_warehouse(tmp_path):
    reports=tmp_path/'reports';reports.mkdir()
    (reports/'quality.json').write_text(json.dumps(dict(
        raw_review_release_ready=True,db=str(tmp_path/'other.sqlite'))),encoding='utf8')
    with pytest.raises(ValueError,match='absent or failed'):
        run(tmp_path/'target.sqlite',reports,tmp_path/'census.json')
