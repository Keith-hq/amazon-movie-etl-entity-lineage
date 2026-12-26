"""Acceptance evidence must remain bounded and independent of label counts."""
import hashlib
import json
from scripts import review_assignment as review


def test_population_is_streamed_and_duplicate_census_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr(review, 'ROOT', tmp_path)
    monkeypatch.setattr(review, 'POPULATIONS', tmp_path / 'evaluation/populations')
    review.POPULATIONS.mkdir(parents=True)
    path = review.POPULATIONS / 'person_population.jsonl'
    raw = b'{"pid":"x"}\n{"pid":"x"}'
    path.write_bytes(raw)
    (review.POPULATIONS / 'person_population_summary.json').write_text(json.dumps({
        'sha256': hashlib.sha256(raw).hexdigest(), 'unique_pairs': 1, 'duplicate_pairs': 1
    }), encoding='utf-8')
    result = review.read_population('person')
    assert result['rows'] == 2
    assert result['reported_unique_pairs'] == 1
    assert result['reported_duplicate_pairs'] == 1
    path.write_bytes(raw + b' ')
    assert review.read_population('person')['reported_unique_pairs'] is None


def test_legacy_generated_human_metadata_cannot_pass_review(tmp_path, monkeypatch):
    monkeypatch.setattr(review, 'ROOT', tmp_path)
    (tmp_path / 'evaluation').mkdir()
    path = tmp_path / 'evaluation/movie_pairs.jsonl'
    path.write_text(json.dumps({'pair_id': 'one', 'annotation_origin': 'human',
                               'label': True, 'split': 'evaluation'}), encoding='utf-8')
    result = review.review_labels('movie')
    assert result['claimed_human_labels'] == 1
    assert result['human_labelled'] == 0
    assert result['metrics'] is None
    assert 'human review confirmation' in result['acceptance_blocker']
