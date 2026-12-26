"""Synthetic checks for review provenance and acceptance exclusions."""
import json

import pytest

from amazon_etl.entities import evaluate_pairs


def write_rows(path, count=100):
    rows = [dict(pair_id=f'test_{i}', split='evaluation', annotation_origin='human',
                 annotation_method='manual_evidence_review', human_review_confirmed=True,
                 review_workflow='ai_assisted_human_review', ai_review={'proposed_label': i < 50},
                 annotator='synthetic test only', annotated_at='2026-11-04T00:00:00Z',
                 evidence='Synthetic regression, never an actual project label', label=i < 50,
                 left={'imdb_id': f'tt{i+1000000}'},
                 right={'imdb_id': f'tt{i+(1000000 if i < 50 else 2000000)}'}) for i in range(count)]
    rows.append(dict(pair_id='reused', evaluation_role='development_example', label=True))
    rows.append(dict(label=None, annotation_origin='unlabelled', split='evaluation'))
    path.write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8')


def test_examples_cannot_satisfy_minimum_sample(tmp_path):
    path = tmp_path/'sample.jsonl'
    write_rows(path, 99)
    with pytest.raises(ValueError, match='100'):
        evaluate_pairs(path)


def test_human_review_reports_ai_assistance_and_excludes_examples(tmp_path):
    path = tmp_path/'sample.jsonl'
    write_rows(path)
    result = evaluate_pairs(path)
    assert result['pairs'] == 100
    assert result['pending_pairs'] == 1
    assert result['excluded_development_examples'] == 1
    assert result['ai_assisted_human_reviewed_pairs'] == 100
    assert 'Not a blind independent assessment' in result['scope']


def test_ai_proposal_alone_is_not_a_human_label(tmp_path):
    path = tmp_path/'ai.jsonl'
    path.write_text(json.dumps(dict(label=None, annotation_origin='unlabelled',
                                   ai_review={'proposed_label': True}))+'\n', encoding='utf-8')
    with pytest.raises(ValueError, match='100'):
        evaluate_pairs(path)
