import sqlite3

import pytest

from dw_project.dwlib.queries import BY_ID, normalise_params


@pytest.fixture
def movies():
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE dim_movie (release_year INTEGER, release_date TEXT, release_precision TEXT)")
        db.executemany("INSERT INTO dim_movie VALUES (?,?,?)", [
            (2000, "2000-02-29", "day"),
            (2001, "2001-11-04", "day"),
            (2001, "2001-11-06", "day"),
            (2001, "2001-11-16", "day"),
            (2001, "2001-12-31", "day"),
            (2001, None, "year"),
            (1998, None, "year"),
            (1999, "1999-01-01", "year"),
        ])
        yield db


@pytest.mark.parametrize(("query_id", "params", "expected"), [
    ("Q26", {"year": 2000, "month": 2}, (1, 1, 1)),
    ("Q26", {"year": 2001, "month": 1}, (0, 4, 5)),
    ("Q27", {"year": 2001, "quarter": 4}, (4, 4, 5)),
    ("Q28", {"year": 0, "weekday": 2}, (2, 5, 8)),
    ("Q28", {"year": 2001, "weekday": 7}, (1, 4, 5)),
    ("Q28", {"year": 2001, "weekday": 1}, (1, 4, 5)),
    ("Q26", {"year": 1998, "month": 1}, (None, 0, 1)),
    ("Q26", {"year": 1999, "month": 1}, (None, 0, 1)),
    ("Q27", {"year": 2026, "quarter": 1}, (None, 0, 0)),
])
def test_calendar_scopes(movies, query_id, params, expected):
    query = BY_ID[query_id]
    assert movies.execute(query["sqlite"], normalise_params(query, params)).fetchone() == expected


@pytest.mark.parametrize(("query_id", "params"), [
    ("Q26", {"month": 13}),
    ("Q27", {"quarter": 0}),
    ("Q28", {"weekday": 8}),
    ("Q26", {"year": 0}),
])
def test_calendar_rejects_invalid_params(query_id, params):
    with pytest.raises(ValueError):
        normalise_params(BY_ID[query_id], params)
