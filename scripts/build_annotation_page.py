"""Build a self-contained human annotation page from immutable candidate queues.

Two queue sources are merged, in this order:

1. `reports/real_evidence/{kind}_evaluation_queue.jsonl` -- the original 100-pair
   queues that the assignment review already recorded.
2. `evaluation/hard_cases/{kind}_hard_cases.jsonl` -- appended hard cases.

Appending means the original pairs keep their `pair_id` and their exact
`left`/`right` payloads, so an already-exported label file stays importable.
The page's import guard compares `left`/`right` byte for byte, which is why the
hard cases must be written by `build_hard_cases.py` rather than edited by hand.

Any agent suggestions staged in `evaluation/{kind}_pairs.suggested.jsonl` are
carried into the page as read-only hints. They never populate the label field:
the reviewer still has to choose and save.
"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "evaluation/index.html"))
    args = parser.parse_args(argv)
    queues = {}
    sources = {}
    for kind in ("movie", "person"):
        base = ROOT / "reports/real_evidence" / f"{kind}_evaluation_queue.jsonl"
        hard = ROOT / "evaluation/hard_cases" / f"{kind}_hard_cases.jsonl"
        rows = load(base)
        sources[kind] = [str(base.relative_to(ROOT))]
        if hard.exists():
            rows += load(hard)
            sources[kind].append(str(hard.relative_to(ROOT)))
        if len({row["pair_id"] for row in rows}) != len(rows):
            raise ValueError(f"Duplicate candidate pair ID in {kind}")
        queues[kind] = rows

    hints = {}
    for kind in ("movie", "person"):
        ai_path = ROOT / "evaluation/ai_review" / f"{kind}_pairs.ai_reviewed.jsonl"
        if ai_path.exists():
            reviewed = load(ai_path)
            by_id = {r['pair_id']: r for r in reviewed}
            if len(by_id) != len(reviewed):
                raise ValueError(f'Duplicate AI review pair in {kind}')
            for original in queues[kind]:
                row = by_id.get(original['pair_id'])
                if (not row or row['left'] != original['left'] or row['right'] != original['right']
                        or row['split'] != original['split']):
                    raise ValueError(f'AI review changed original candidate {original["pair_id"]}')
            if any(r.get('label') is not None or r.get('annotation_origin') != 'unlabelled'
                   or r.get('human_review_confirmed') is not False for r in reviewed):
                raise ValueError('AI pre-review must not contain human labels')
            queues[kind] = reviewed
            sources[kind].append(str(ai_path.relative_to(ROOT)))
        suggested = ROOT / "evaluation" / f"{kind}_pairs.suggested.jsonl"
        if suggested.exists():
            hints[kind] = {
                row["pair_id"]: row["agent_suggestion"]
                for row in load(suggested)
                if row.get("agent_suggestion")
            }
        else:
            hints[kind] = {}

    approved_batch = None
    approval_path = ROOT / 'reports/review/batch_approval.json'
    if approval_path.exists():
        approval = json.loads(approval_path.read_text(encoding='utf-8'))
        approved_batch = {}
        for kind in ('movie', 'person'):
            entry = approval['entities'][kind]
            official = ROOT / entry['file']
            ai_source = ROOT / 'evaluation/ai_review' / f'{kind}_pairs.ai_reviewed.jsonl'
            if (hashlib.sha256(official.read_bytes()).hexdigest() != entry['sha256']
                    or hashlib.sha256(ai_source.read_bytes()).hexdigest() != entry['ai_source_sha256']):
                raise ValueError('Batch approval is stale; review before rebuilding page')
            approved_batch[kind] = entry['metrics']['pairs']
        approved_batch['approval_id'] = approval['approval_id']
    template = (ROOT / "data/annotation_page.html").read_text(encoding="utf-8")
    payload = (json.dumps({"queues": queues, "hints": hints, "approved_batch": approved_batch}, ensure_ascii=False)
               .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace("__CANDIDATE_DATA__", payload), encoding="utf-8")
    print(json.dumps({
        "page": str(output.resolve()),
        "queue_sizes": {k: len(v) for k, v in queues.items()},
        "sources": sources,
        "hints": {k: len(v) for k, v in hints.items()},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
