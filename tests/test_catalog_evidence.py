"""Identity rules must withstand collisions, misleading brands and chronology."""
from scripts.build_catalog_evidence import choose_identity, excluded_product, edition_values, edition_differences


def test_edition_requires_substantive_not_presentation_difference():
    assert edition_differences({'language':'English (Dolby 2.0)', 'subtitles':'English, French'},
                              {'language':'English', 'subtitles':'French, English'}) == ({}, {})
    differences, basis = edition_differences({'language':'English, French'},
                                           {'language':'English, Spanish'})
    assert set(differences) == {'language'}
    assert basis['language'] == [['english', 'french'], ['english', 'spanish']]


def test_title_and_brand_alone_do_not_supply_identity():
    item = {'brand':'Actual Actor','fields':{},'first_review_year':2010}
    work = {'tconst':'tt1111111','titleType':'movie','startYear':'2008'}
    people = {'nm1111111':{'primaryName':'Actual Actor'}}
    assert choose_identity(item,[work],people,{}, {})[0] is None
    # An actor who appears only in a different movie cannot corroborate this one.
    credits = {'tt2222222':[{'nconst':'nm1111111','category':'actor'}]}
    assert choose_identity(item,[work],people,credits,{})[0] is None


def test_unique_same_work_credit_accepts_but_collisions_and_future_reject():
    item = {'brand':'Actual Actor','fields':{},'first_review_year':2010}
    people = {'nm1111111':{'primaryName':'Actual Actor'}}
    work = {'tconst':'tt1111111','titleType':'movie','startYear':'2008'}
    credit = {'nconst':'nm1111111','category':'actor'}
    principals = {'tt1111111':[credit]}
    assert choose_identity(item,[work],people,principals,{})[0]['work'] == work
    for other_type in ('movie','tvSeries','short'):
        other = {**work,'tconst':'tt2222222','titleType':other_type}
        assert choose_identity(item,[work,other],people,{**principals,'tt2222222':[credit]}, {}) == (None,'ambiguous_credits')
    assert choose_identity(item,[{**work,'startYear':'2011'}],people,principals,{}) == (None,'historical_year_conflict')
    assert choose_identity(item,[{**work,'titleType':'tvMovie'}],people,principals,{}) == (None,'supported_work_is_not_movie')


def test_brands_must_be_exact_and_multi_token():
    work = {'tconst':'tt1111111','titleType':'movie','startYear':'2008'}
    principals = {'tt1111111':[{'nconst':'nm1111111'}]}
    people = {'nm1111111':{'primaryName':'Actual Actor'}}
    for brand in ('Actor', 'Actual Actors', 'Actual Actor Studio'):
        assert choose_identity({'brand':brand,'fields':{},'first_review_year':2010},[work],people,principals,{})[0] is None


def test_package_exclusion_and_edition_does_not_invent_release_date():
    assert excluded_product('Film: double feature', ['Movies & TV'])
    assert excluded_product('Some Film', ['Movies & TV','TV Shows'])
    assert not excluded_product('A Single Film [DVD]', ['Movies & TV','Movies'])
    assert edition_values({'title':'A Single Film [DVD]', 'details':{'\n Language: ':'French'}},{}) == {'format':'DVD','language':'French'}
    assert 'release_year' not in edition_values({'details':{'DVD Release Date':'May 1, 2001'}},{})
