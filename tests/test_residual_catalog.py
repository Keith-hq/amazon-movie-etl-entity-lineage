from scripts.resolve_residual_catalog import title_matches_movie, norm_title, strip_edition, COLLECTION_TITLE, MULTI_WORK_PACK, SEASON_SERIES


def test_title_match_allows_edition_wording_only():
    assert title_matches_movie("Bottle Rocket", "Bottle Rocket")
    assert title_matches_movie("Bottle Rocket [VHS]", "Bottle Rocket")
    assert title_matches_movie("Gladiator Signature Selection", "Gladiator")
    assert not title_matches_movie("El Mariachi / Desperado", "Desperado")
    assert not title_matches_movie("The Mummy / The Mummy's Curse", "The Mummy")


def test_series_and_collection_wording():
    assert SEASON_SERIES.search("Lost: The Complete First Season")
    assert SEASON_SERIES.search("Touching Evil Series 1 [VHS]")
    assert not SEASON_SERIES.search("The John Wayne Collection, Vol. 2")
    assert COLLECTION_TITLE.search("Godfather Trilogy")
    assert COLLECTION_TITLE.search("Ernest (Triple Feature)")
    assert MULTI_WORK_PACK.search("El Mariachi / Desperado")
    assert not MULTI_WORK_PACK.search("Beauty and the Beast")


def test_edition_strip():
    assert strip_edition("Texas Carnival [VHS]") == "Texas Carnival"
    assert norm_title(strip_edition("The Cellar [VHS]")) == "the cellar"
