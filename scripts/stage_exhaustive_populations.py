"""Stage complete-population annotation files for the two open hard targets.

Input : evaluation/populations/*.jsonl  (exhaustive, produced by
        scripts/build_exhaustive_populations.py)
Output: two file layouts, because "complete" and "independently labelled" pull
        in opposite directions and the metric code refuses to blur them.

  evaluation/populations/{kind}_complete_unlabelled.jsonl
        The whole population, label=null. This is the coverage deliverable: it
        proves no candidate was dropped. It is NOT an evaluation input.

  evaluation/populations/{kind}_labelled.jsonl
        Only rows whose label is settled by an identifier-level comparison that
        cannot be argued either way (same official id => same entity; different
        official id on a record whose titleTypes differ => different works).
        Every row carries `label_basis` naming the exact comparison, plus the
        record locators needed to re-read the source line.

  evaluation/populations/{kind}_pending_human.jsonl
        Rows whose label needs evidence this project cannot reach: an external
        identity source, or a titleType for one of the two sides (the frozen
        snapshots only carry title.basics for works that the product metadata
        linked, so other titles have no type).

Never promote a pending row into the labelled file by guessing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write(path: Path, rows: list[dict]) -> dict:
    path.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")
    return {"file": str(path), "rows": len(rows),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def enrich(row: dict, label, basis, note, annotator, stamped) -> dict:
    row = dict(row)
    row["label"] = label
    row["label_basis"] = basis
    row["evidence"] = note
    if label is None:
        row["annotation_origin"] = "unlabelled"
        row["review_status"] = "pending_human_annotation"
        row["annotator"] = None
        row["annotated_at"] = None
    else:
        row["annotation_origin"] = "agent_suggestion"
        row["annotation_method"] = "programmatic_identifier_comparison"
        row["human_review_confirmed"] = False
        row["review_status"] = "pending_human_annotation"
        row["annotator"] = None
        row["annotated_at"] = stamped
    return row


def stage_movies(path: Path, out: Path, annotator: str, stamped: str) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    labelled, pending = [], []
    bands = Counter()
    for row in rows:
        work = row.get("work_evidence") or {}
        title_type = work.get("titleType")
        year = work.get("startYear")
        if title_type == "movie":
            label = True
            basis = "same_explicit_imdb_work_id_and_work_titleType_is_movie"
            note = (
                f"两侧商品描述里都显式链接了 {work.get('imdb_id')}，该作品在 title.basics 中 "
                f"titleType=movie、primaryTitle=\"{work.get('primaryTitle')}\"、startYear={year}。"
                "同一作品编号下的两个商品是同一部电影的两个发行版本（载体/版本不同，作品相同），"
                "按「作品身份」判定为同一实体。条码、载体、版本号与作品身份无关。"
            )
        elif title_type and title_type != "movie":
            label = False
            basis = "shared_id_is_a_series_not_a_film"
            note = (
                f"两个商品都链接 {work.get('imdb_id')}，但该编号在 title.basics 中 "
                f"titleType={title_type}（{work.get('primaryTitle')}），不是电影。"
                "同一个剧集编号被两个商品共用，只说明两者属于同一剧集品牌，"
                "不说明两个商品是同一件发行物。判定为不同实体。"
            )
        else:
            label = None
            basis = "work_titleType_not_in_frozen_snapshot"
            note = (
                "冻结快照中未收录该作品的 title.basics 记录，无法确认它是电影还是剧集，"
                "因此无法判定两个商品是否属于同一部电影。保持待确认。"
                + (f" 产品侧标题：左侧 \"{row['left'].get('title')}\"；"
                   f"右侧 \"{row['right'].get('title')}\"。")
            )
        rows_dst = enrich(row, label, basis, note, annotator, stamped)
        rows_dst["label_band"] = ("auto_consistent" if title_type == "movie"
                                  else "contradicted" if title_type
                                  else "insufficient_evidence")
        bands[rows_dst["label_band"]] += 1
        (labelled if label is not None else pending).append(rows_dst)

    complete = out / "movie_complete_unlabelled.jsonl"
    complete.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")
    return {
        "population_rows": len(rows),
        "bands": dict(bands),
        "complete": str(complete),
        "labelled": write(out / "movie_labelled.jsonl", labelled),
        "pending_human": write(out / "movie_pending_human.jsonl", pending),
    }


def stage_persons(path: Path, out: Path, annotator: str, stamped: str,
                  bootstrap: bool) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    labelled, pending = [], []
    bands = Counter()
    for row in rows:
        if bootstrap:
            # Same letters, different nconst. IMDb gives no field saying whether
            # these are one human; only an external identity source can settle it.
            label = None
            basis = "requires_external_identity_source"
            note = (
                f"两侧姓名字母相同（忽略大小写、变音符、连字符与空格），但 nconst 不同："
                f"{row['left']['external_id']} / {row['right']['external_id']}。"
                "name.basics 不含「这两个 nconst 是同一人」的字段；IMDb 人物页返回 202 反爬、"
                "Wikidata/Wikipedia REST TLS 不可达，无法核到外部身份源。保持待确认，不猜测。"
            )
            band = "requires_external_evidence"
        else:
            label = None
            basis = "unassigned"
            note = None
            band = "unassigned"
        rows_dst = enrich(row, label, basis, note, annotator, stamped)
        rows_dst["label_band"] = band
        bands[band] += 1
        (labelled if label is not None else pending).append(rows_dst)

    complete = out / "person_complete_unlabelled.jsonl"
    complete.write_text("".join(dump(r) + "\n" for r in rows), encoding="utf-8")
    return {
        "population_rows": len(rows),
        "bands": dict(bands),
        "complete": str(complete),
        "labelled": write(out / "person_labelled.jsonl", labelled),
        "pending_human": write(out / "person_pending_human.jsonl", pending),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotator", default="黄奇")
    parser.add_argument("--stamp", default=now())
    parser.add_argument("--bootstrap-person", action="store_true",
                        help="stage the person population as pending (no label is derivable)")
    args = parser.parse_args(argv)

    pop = ROOT / "evaluation/populations"
    out = ROOT / "evaluation/populations"
    summary = {
        "generated_at": now(),
        "annotator": args.annotator,
        "stamped_at": args.stamp,
        "movie": stage_movies(pop / "movie_cross_version_population.jsonl", out,
                              args.annotator, args.stamp),
        "person": stage_persons(pop / "person_name_variant_population.jsonl", out,
                                args.annotator, args.stamp, args.bootstrap_person),
    }
    (out / "staging_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
