"""Stage agent suggestions for the human evaluation queue.

This script deliberately does NOT produce human labels. It writes
`*.suggested.jsonl` where:

* `annotation_origin` stays `unlabelled`, `label` stays null, `annotator` stays
  null. Those three fields are the ones `evaluate_pairs` requires, so an
  unconfirmed suggestion can never be mistaken for acceptance evidence.
* `agent_suggestion` carries what a reviewer would want to see first: the
  proposed boolean, the rule's own decision, and the exact source locators that
  support or contradict the proposal.

The human then opens `evaluation/index.html`, loads these files, and either
accepts or overrides each line before saving under their own name.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amazon_etl.entities import predict_pair  # noqa: E402

QUEUES = {
    "movie": [
        ROOT / "reports/real_evidence/movie_evaluation_queue.jsonl",
        ROOT / "evaluation/hard_cases/movie_hard_cases.jsonl",
    ],
    "person": [
        ROOT / "reports/real_evidence/person_evaluation_queue.jsonl",
        ROOT / "evaluation/hard_cases/person_hard_cases.jsonl",
    ],
}


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def locator(side, kind):
    """Human-readable pointer into the frozen source line."""
    evidence = side.get("source_evidence") or {}
    parts = []
    if evidence.get("source_url"):
        parts.append(evidence["source_url"])
    if evidence.get("record_number") is not None:
        parts.append(f"record_number={evidence['record_number']}")
    identifier = side.get("imdb_id") or side.get("external_id") or side.get("product_id")
    if identifier:
        parts.append(f"id={identifier}")
    return "; ".join(parts) or "no locator"


def build_movie_suggestion(row):
    left, right = row["left"], row["right"]
    left_id, right_id = left.get("imdb_id"), right.get("imdb_id")
    left_product = left.get("product_id")
    stratum = row.get("sampling_stratum", "")

    if left_id and right_id and left_id == right_id and left_product:
        label = True
        basis = "same_imdb_work_id"
        reason = (f"Both sides resolve to IMDb work {left_id}. The left side is a product "
                  f"({left_product}) that explicitly links to it, so the product is an "
                  f"edition of that work.")
    elif left_id and right_id and left_id != right_id:
        label = False
        basis = "distinct_imdb_work_ids"
        reason = (f"Official IMDb work ids differ ({left_id} vs {right_id}); same title does "
                  f"not establish the same work.")
    elif stratum == "collection_multi_work_package":
        label = False
        basis = "package_is_not_one_work"
        reason = ("A product that bundles several works is not identical to any single work "
                  "inside it; the relation is containment, not identity.")
    elif stratum == "same_work_multiple_asin":
        label = True
        basis = "same_imdb_work_id_across_editions"
        reason = "Two ASINs carry the same official IMDb work id; these are editions of one work."
    elif stratum == "carrier_suffix_title_defect":
        label = None
        basis = "title_only_evidence_insufficient"
        reason = ("Product title carries a carrier suffix or is truncated, and no independent "
                  "work id is on the left side. Deciding this needs the human to confirm the "
                  "underlying work; kept as pending.")
    else:
        label = None
        basis = "insufficient_identifier"
        reason = "Neither side carries a work identifier strong enough to decide."

    return {
        "label": label,
        "entity_type": "movie",
        "basis": basis,
        "reason": reason,
        "left_locator": locator(left, "movie"),
        "right_locator": locator(right, "movie"),
        "rule_decision": predict_pair(left, right, "movie"),
        "reviewer_must_check": (
            "Open the IMDb title page for each id and confirm both describe the same film. "
            "For a product side, confirm the product really is an edition of that film and not "
            "a bundle."),
    }


def build_person_suggestion(row):
    left, right = row["left"], row["right"]
    left_id, right_id = left.get("external_id"), right.get("external_id")
    left_name, right_name = left.get("name") or "", right.get("name") or ""
    stratum = row.get("sampling_stratum", "")
    left_ev = left.get("source_evidence") or {}
    right_ev = right.get("source_evidence") or {}

    if left_id and right_id and left_id == right_id and left_name == right_name:
        label = True
        basis = "same_imdb_person_id"
        reason = f"Both sides carry IMDb person id {left_id}; identical name and id."
    elif left_id and right_id and left_id != right_id:
        if stratum == "name_variant_different_person_ids":
            label = None
            basis = "spelling_variant_needs_identity_evidence"
            reason = (f"Names differ only in spacing, hyphenation or diacritics "
                      f"({left_name!r} vs {right_name!r}) but IMDb person ids differ "
                      f"({left_id} vs {right_id}). Whether this is one real person recorded "
                      f"twice, or two people with near-identical names, cannot be settled by "
                      f"the strings alone.")
        elif stratum == "same_name_possible_upstream_duplicate":
            years = (left_ev.get("birthYear"), right_ev.get("birthYear"))
            shared = set((left_ev.get("knownForTitles") or "").split(",")) & set(
                (right_ev.get("knownForTitles") or "").split(","))
            shared.discard("\\N")
            label = None
            basis = "possible_upstream_duplicate_needs_identity_evidence"
            reason = (f"Identical name, different person ids ({left_id} vs {right_id}). "
                      f"Birth years {years[0]} and {years[1]}; "
                      f"{len(shared)} shared known-for titles. Distinct ids do not prove "
                      f"distinct real people.")
        else:
            label = False
            basis = "distinct_imdb_person_ids"
            reason = f"Official IMDb person ids differ ({left_id} vs {right_id})."
    elif stratum == "explicit_work_link_director_role_and_name":
        label = True
        basis = "same_id_via_director_credit"
        reason = (f"The product's director credit ({left_name}) is tied to IMDb person "
                  f"{left_id}, which is the same record on the right side.")
    else:
        label = None
        basis = "insufficient_identifier"
        reason = "No person id on at least one side."

    return {
        "label": label,
        "entity_type": "person",
        "basis": basis,
        "reason": reason,
        "left_locator": locator(left, "person"),
        "right_locator": locator(right, "person"),
        "rule_decision": predict_pair(left, right, "person"),
        "reviewer_must_check": (
            "Look at birth/death years, professions and known-for titles on both records. "
            "If they overlap, decide whether the two ids are the same human being."),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "evaluation"))
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    for kind, paths in QUEUES.items():
        rows = []
        for path in paths:
            if not path.exists():
                raise FileNotFoundError(path)
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        seen = set()
        staged = []
        for row in rows:
            if row["pair_id"] in seen:
                raise ValueError(f"duplicate pair_id {row['pair_id']}")
            seen.add(row["pair_id"])
            suggestion = (build_movie_suggestion if kind == "movie" else build_person_suggestion)(row)
            out = dict(row)
            # The three fields evaluate_pairs demands stay empty on purpose.
            out["annotation_origin"] = "unlabelled"
            out["label"] = None
            out["annotator"] = None
            out["annotated_at"] = None
            out["evidence"] = None
            out["review_status"] = "agent_suggested_pending_human"
            out["agent_suggestion"] = suggestion
            staged.append(out)
        path = output / f"{kind}_pairs.suggested.jsonl"
        path.write_text("".join(dump(r) + "\n" for r in staged), encoding="utf-8")
        counts = Counter(r["agent_suggestion"]["label"] for r in staged)
        summary[kind] = {
            "file": str(path),
            "pairs": len(staged),
            "suggested_true": counts.get(True, 0),
            "suggested_false": counts.get(False, 0),
            "suggested_pending": counts.get(None, 0),
            "strata": dict(Counter(r["sampling_stratum"] for r in staged)),
            "annotation_origin": "unlabelled",
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
