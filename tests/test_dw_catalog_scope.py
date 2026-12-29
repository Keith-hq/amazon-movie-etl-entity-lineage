from dw_project.scripts.reconcile_catalog import movie_decision, prior_classification
from dw_project.scripts.reconcile_review_editions import corroborate, edition_title


def test_tv_and_video_never_enter_feature_scope_on_an_imdb_link_alone():
    assert movie_decision('movie', [('imdb:tt1', 'tvSeries', 'source')], set()) == (
        'series', None, 'confirmed_imdb_tv_type')
    assert movie_decision('movie', [('imdb:tt2', 'tvMovie', 'source')], set())[1] is None
    assert movie_decision('movie', [('imdb:tt3', 'video', 'source')], set())[0] == 'uncertain'


def test_collection_and_conflicting_identity_remain_unattributed():
    a = ('imdb:tt1', 'movie', 'source')
    b = ('imdb:tt2', 'movie', 'another-source')
    assert movie_decision('collection', [a], set())[1] is None
    assert movie_decision('uncertain', [a, b], set())[1] is None
    assert movie_decision('uncertain', [a, a], set())[:2] == ('movie', 'imdb:tt1')
    assert prior_classification('Example [DVD]', [['Movies & TV', 'Movies']]) is None
    assert prior_classification('Example Season 2 [DVD]', [['Movies & TV', 'TV']]) == 'series'


def test_retail_review_pool_needs_title_and_independent_reviewers():
    assert edition_title('The Polar Express (Two-Disc Widescreen Edition) [DVD]') == 'the polar express'
    assert edition_title('Example (Complete Series) [DVD]') != 'example'
    item = {'x': ('r1', 'user_a'), 'y': ('r2', 'user_a'), 'z': ('r3', 'user_b')}
    assert corroborate(item, item) is None
    item['z'] = ('r3', 'user_c')
    item['y'] = ('r2', 'user_b')
    assert corroborate(item, item)['distinct_reviewers'] == 3
