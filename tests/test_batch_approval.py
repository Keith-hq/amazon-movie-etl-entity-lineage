"""Regression checks for explicitly authorized batch transcription."""
from copy import deepcopy

import pytest

from scripts.approve_ai_review_batch import apply_confirmation


@pytest.fixture
def approval():
    return dict(statement='Synthetic authorization for tests only',
                reviewer='test-only reviewer', recorded_at='2026-11-05T00:00:00Z',
                approval_id='test-only')


@pytest.fixture
def pair():
    return dict(pair_id='test-only', split='evaluation', annotation_origin='unlabelled',
                label=None, human_review_confirmed=False,
                left={'external_id': 'test-left'}, right={'external_id': 'test-right'},
                ai_review=dict(proposed_label=True, reason='Synthetic fixture',
                               evidence={'record': 'test only'}, human_reviewed=False))


@pytest.mark.parametrize('verdict', [True, False])
def test_explicit_acceptance_preserves_identity_and_ai_original(pair, approval, verdict):
    pair['ai_review']['proposed_label'] = verdict
    original = deepcopy(pair)
    result = apply_confirmation(pair, approval)
    assert pair == original
    for field in ('pair_id', 'split', 'left', 'right', 'ai_review'):
        assert result[field] == original[field]
    assert result['label'] is verdict
    assert result['human_review_confirmed'] is True
    assert result['review_confirmation_mode'] == 'explicit_batch_acceptance'
    assert result['human_approval_statement'] == approval['statement']
    assert result['annotation_entry_method'] == 'agent_transcription_of_explicit_user_batch_acceptance'


def test_uncertainty_does_not_become_false_label(pair, approval):
    pair['ai_review']['proposed_label'] = None
    result = apply_confirmation(pair, approval)
    assert result['label'] is None
    assert result['annotation_origin'] == 'unlabelled'
    assert result['human_review_confirmed'] is False


def test_development_example_receives_no_evaluation_label(pair, approval):
    pair['evaluation_role'] = 'development_example'
    assert apply_confirmation(pair, approval) == pair


@pytest.mark.parametrize('missing', ['statement', 'reviewer'])
def test_missing_authorization_is_rejected(pair, approval, missing):
    approval.pop(missing)
    with pytest.raises(ValueError, match='required'):
        apply_confirmation(pair, approval)


def test_existing_human_label_cannot_be_overwritten(pair, approval):
    pair.update(label=False, annotation_origin='human')
    with pytest.raises(ValueError, match='unlabelled AI original'):
        apply_confirmation(pair, approval)
