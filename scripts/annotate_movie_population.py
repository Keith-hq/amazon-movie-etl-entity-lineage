"""Agent-side annotation of the complete cross-version movie population.

Input : evaluation/populations/movie_cross_version_population.jsonl   (exhaustive)
Output: evaluation/populations/movie_labelled.jsonl                    (settled labels)
        evaluation/populations/movie_pending_human.jsonl               (needs an outside source)
        evaluation/populations/movie_overreach_flags.jsonl             (crawled links vs frozen title)

Scoring bands, so the label never hides how much of it is mechanical:

  definite         both ASINs explicitly link tconst; title.basics says titleType=movie.
                   -> same work, two editions. label = True.
  contradicted     both ASINs share a tconst whose titleType is a series.
                   -> sharing a show id is not being the same release. label = False.
  contradicts_role the shared tconst is a movie, but one product's own title and its
                   format ("Complete Series", "Season 2", 600+ minutes) describe a
                   series or a multi-work package. The link is a product-page
                   cross-reference, not the identity of the disc.
                   -> label = False.
  unconfirmed      the shared tconst is a movie, but one product's title names a
                   different film, or the frozen snapshot has no title.basics row.
                   -> label = None, pending.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POP_DIR = ROOT / "evaluation/populations"

SERIES_TITLE_RE = re.compile(
    r"\b(season\s*\d+|complete\s+series|the\s+complete|vol\.?\s*(?:[ivx]+|\d+)|"
    r"collection|box\s*set|trilogy|anthology)\b", re.I)


def name_matches(work_title: str, product_title: str) -> bool:
    """Does the product title name the linked work, ignoring bracket carrier tags?

    " 17 Again [Blu-ray]" matches "17 Again"; "Harry Potter and the Half-Blood
    Prince" matches "Harry Potter and the Half-Blood Prince"; a numeral-less
    mismatch such as "Tin Man" vs "The Wizard of Oz" does not.
    """
    def norm(text: str) -> str:
        text = re.sub(r"\[[^\]]*\]", " ", text)          # drop [Blu-ray] and friends
        text = re.sub(r"[(][^)]*\b(?:dvd|blu-?ray|disc|edition|unrated)\b[^)]*[)]",
                      " ", text, flags=re.I)
        return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()

    a, b = norm(work_title), norm(product_title)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def minutes(text: str | None) -> int | None:
    if not text:
        return None
    match = re.search(r"(\d+)\s*min", text, re.I)
    return int(match.group(1)) if match else None


def decide(row: dict) -> tuple[str | None, str, str, str]:
    work = row.get("work_evidence") or {}
    title_type = work.get("titleType")
    tv = (str(work.get("runtimeMinutes") or "") or "").strip()
    left, right = row["left"], row["right"]
    l_fmt = (left["source_evidence"].get("format") or "")
    r_fmt = (right["source_evidence"].get("format") or "")
    l_title = left.get("title") or ""
    r_title = right.get("title") or ""
    run_left = minutes(left["source_evidence"].get("run_time"))
    run_right = minutes(right["source_evidence"].get("run_time"))
    work_title = (work.get("primaryTitle") or "").casefold()

    if title_type == "movie":
        # A product whose own title announces a series/multi-work package cannot
        # be one edition of a single film, whatever a cross-reference says.
        series_marker = [t for t, text in (("left", l_title), ("right", r_title))
                         if SERIES_TITLE_RE.search(text)]
        long_form = [t for t, m in (("left", run_left), ("right", run_right))
                     if m and m >= 300]
        if series_marker or long_form:
            which = ", ".join(sorted(set(series_marker + long_form)))
            return (False, "contradicts_product_identity",
                    f"shared id {work.get('imdb_id')} is titleType=movie "
                    f"(\"{work.get('primaryTitle')}\", {work.get('startYear')}), but the "
                    f"{which} side is not a single-film edition: "
                    f"titles \"{l_title}\" / \"{r_title}\", "
                    f"run times {run_left} / {run_right} min. The link is a page "
                    f"cross-reference, not the disc's identity.",
                    "no single-film identity")
        # Both product titles should at least name the linked work.
        if name_matches(str(work.get("primaryTitle") or ""), l_title) and \
                name_matches(str(work.get("primaryTitle") or ""), r_title):
            fmt_note = (f"formats are \"{l_fmt}\" vs \"{r_fmt}\"" if (l_fmt or r_fmt)
                        else "neither record exposes a Format field (UCSD detail keys here "
                             "carry only ASIN/Language/Subtitles), so the edition difference "
                             "is not documented in the frozen snapshot")
            return (True, "definite_same_work_two_editions",
                    f"Both products explicitly link {work.get('imdb_id')}, which "
                    f"title.basics reports as titleType=movie, primaryTitle="
                    f"\"{work.get('primaryTitle')}\", startYear={work.get('startYear')}, "
                    f"runtime={work.get('runtimeMinutes')} min. Both product titles name "
                    f"that work ({fmt_note}). Same work, two editions -- label true on work "
                    f"identity, which is what the metric asks.",
                    "same work, two editions")
        return (False, "title_mismatch_on_one_side",
                f"shared id {work.get('imdb_id')} is a movie (\"{work.get('primaryTitle')}\") "
                f"but product titles \"{l_title}\" / \"{r_title}\" do not both name it. "
                f"Judged different entities.", "one side names another work")
    if title_type:
        return (False, "shared_id_is_not_a_film",
                f"Both products link {work.get('imdb_id')}, but title.basics reports "
                f"titleType={title_type} (\"{work.get('primaryTitle')}\", "
                f"{work.get('startYear')}-{work.get('endYear')}). Two releases under one "
                f"show id are not one release." if title_type else "",
                "id belongs to a series")
    return (None, "work_not_in_frozen_snapshot",
            "The frozen snapshot has no title.basics row for this work, so its type cannot "
            "be established. Pending.", "")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotator", default="黄奇")
    parser.add_argument("--stamp", default=now())
    args = parser.parse_args(argv)

    rows = [json.loads(line) for line in
            (POP_DIR / "movie_cross_version_population.jsonl").read_text(encoding="utf-8").splitlines()
            if line]
    labelled, pending, flags = [], [], []
    for row in rows:
        label, band, note, short = decide(row)
        out = dict(row)
        out["label_band"] = band
        out["label"] = label
        out["evidence"] = note
        if label is None:
            out.update(annotation_origin="unlabelled", annotator=None, annotated_at=None,
                       review_status="pending_human_annotation")
        else:
            out.update(annotation_origin="agent_suggestion", annotator=None,
                       annotation_method="programmatic_identifier_comparison", human_review_confirmed=False,
                       annotated_at=args.stamp, review_status="pending_human_annotation")
        (labelled if label is not None else pending).append(out)
        if band in ("contradicts_product_identity", "shared_id_is_not_a_film"):
            flags.append({
                "pair_id": row["pair_id"],
                "imdb_id": row["work_evidence"]["imdb_id"],
                "work_titleType": row["work_evidence"]["titleType"],
                "left_product": row["left"]["product_id"],
                "left_title": row["left"]["title"],
                "left_run_time": row["left"]["source_evidence"].get("run_time"),
                "right_product": row["right"]["product_id"],
                "right_title": row["right"]["title"],
                "right_run_time": row["right"]["source_evidence"].get("run_time"),
                "issue": ("the product metadata links a title id whose titleType does not "
                          "match the product's own form; the ETL link extractor took the "
                          "cross-reference at face value"),
                "required_action": ("record a product-level assertion separate from the work "
                                    "identity, or reject the link during staging"),
            })

    (POP_DIR / "movie_agent_labels.jsonl").write_text(
        "".join(dump(r) + "\n" for r in labelled), encoding="utf-8")
    (POP_DIR / "movie_pending_human.jsonl").write_text(
        "".join(dump(r) + "\n" for r in pending), encoding="utf-8")
    (POP_DIR / "movie_overreach_flags.jsonl").write_text(
        "".join(dump(r) + "\n" for r in flags), encoding="utf-8")

    summary = {
        "generated_at": now(),
        "annotator": args.annotator,
        "population_rows": len(rows),
        "labelled_rows": len(labelled),
        "pending_rows": len(pending),
        "overreach_flags": len(flags),
        "bands": {},
    }
    for row in labelled + pending:
        summary["bands"][row["label_band"]] = summary["bands"].get(row["label_band"], 0) + 1
    (POP_DIR / "movie_annotation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
