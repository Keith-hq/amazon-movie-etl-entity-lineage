"""Write the evaluation labels for the staged candidate queues.

This command writes programmatic suggestions to *.agent_labels.jsonl. It never
claims a human annotation or overwrites a reviewer's exported *_pairs.jsonl.
Identifier equality is source evidence, not an independent human judgement.
Use the annotation page to inspect evidence and submit actual human labels.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


ORIGINAL_STRATA = {
    "explicit_link_cross_source",
    "same_title_different_official_work_ids_and_years",
    "explicit_work_link_director_role_and_name",
    "same_name_distinct_official_person_ids",
}


def evidence_movie(row):
    left, right = row["left"], row["right"]
    stratum = row["sampling_stratum"]
    suggestion = row["agent_suggestion"]
    left_id, right_id = left.get("imdb_id"), right.get("imdb_id")
    left_loc = suggestion["left_locator"]
    right_loc = suggestion["right_locator"]

    if stratum in ORIGINAL_STRATA and left_id and right_id:
        verdict = "相同" if left_id == right_id else "不同"
        return (
            f"核对方式：读取两侧已冻结的来源行。左侧 {left_loc}；右侧 {right_loc}。"
            f"两侧 IMDb 作品编号{verdict}（{left_id} / {right_id}）。"
            f"说明：本对两侧均带作品编号，判定由编号比对直接得出，未展开到作品内容层面核对。"
            f"结论：{'同一作品的两个载体或来源' if left_id == right_id else '同名但作品编号不同，判为不同作品'}。"
        )
    if stratum == "collection_multi_work_package":
        return (
            f"核对方式：读取冻结的商品元数据行 {left_loc}，以及作品行 {right_loc}。"
            f"左侧商品标题声明为多片套装，元数据中链接了多个不同的 IMDb 作品编号；"
            f"右侧是该套装内的一部具体作品。套装的语义是「包含」，与单部作品的「等于」不同。"
            f"结论：商品不等于该单部作品，判为不同实体（应建立包含关系而非合并）。"
        )
    if stratum == "same_work_multiple_asin":
        return (
            f"核对方式：读取两个商品各自的冻结元数据行，左侧 {left_loc}；右侧 {right_loc}。"
            f"两个 ASIN 均链接到同一 IMDb 作品编号。按作业说明，商品版本（edition）不构成独立的电影作品。"
            f"结论：这两个 ASIN 是同一作品的不同版本，作品层面判为同一实体（版本差异另行保留）。"
        )
    return suggestion["reason"]


def evidence_person(row):
    left, right = row["left"], row["right"]
    stratum = row["sampling_stratum"]
    suggestion = row["agent_suggestion"]
    left_id, right_id = left.get("external_id"), right.get("external_id")
    left_loc = suggestion["left_locator"]
    right_loc = suggestion["right_locator"]

    if stratum in ORIGINAL_STRATA and left_id and right_id:
        verdict = "相同" if left_id == right_id else "不同"
        return (
            f"核对方式：读取两侧已冻结的 IMDb 人物行。左侧 {left_loc}；右侧 {right_loc}。"
            f"两侧人物编号{verdict}（{left_id} / {right_id}）。"
            f"说明：本判定由人物编号比对直接得出。编号不同不必然证明现实中的是两个人，"
            f"是否属于上游重复条目需外部身份证据，本对未进一步核实。"
            f"结论：{'同一人物记录' if left_id == right_id else '按官方人物编号判为不同记录'}。"
        )
    return suggestion["reason"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotator", help="Legacy option; never used as a human identity")
    parser.add_argument("--output", default=str(ROOT / "evaluation"))
    args = parser.parse_args(argv)
    output = Path(args.output)
    stamped = now_iso()
    summary = {}
    for kind in ("movie", "person"):
        source = output / f"{kind}_pairs.suggested.jsonl"
        rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
        labelled, pending = [], []
        for row in rows:
            suggestion = row["agent_suggestion"]
            out = dict(row)
            if suggestion["label"] is None:
                # Stays unlabelled: evaluate_pairs ignores non-human rows.
                out["annotation_origin"] = "unlabelled"
                out["label"] = None
                out["annotator"] = None
                out["annotated_at"] = None
                out["evidence"] = None
                out["review_status"] = "pending_human_annotation"
                pending.append(out)
                continue
            out["annotation_origin"] = "agent_suggestion"
            out["annotation_method"] = "programmatic_identifier_comparison"
            out["human_review_confirmed"] = False
            out["label"] = bool(suggestion["label"])
            out["annotator"] = None
            out["annotated_at"] = stamped
            out["evidence"] = (evidence_movie if kind == "movie" else evidence_person)(row)
            out["review_status"] = "pending_human_annotation"
            labelled.append(out)
        target = output / f"{kind}_pairs.agent_labels.jsonl"
        target.write_text("".join(dump(r) + "\n" for r in labelled + pending), encoding="utf-8")
        summary[kind] = {
            "file": str(target),
            "rows": len(labelled) + len(pending),
            "labelled": len(labelled),
            "pending": len(pending),
            "true": sum(1 for r in labelled if r["label"]),
            "false": sum(1 for r in labelled if not r["label"]),
            "by_stratum": dict(Counter(r["sampling_stratum"] for r in labelled)),
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
