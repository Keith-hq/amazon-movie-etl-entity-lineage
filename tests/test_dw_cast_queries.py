import sqlite3

import pytest

from dw_project.dwlib.queries import BY_ID, normalise_params


@pytest.fixture()
def cast_warehouse():
    with sqlite3.connect(':memory:') as con:
        con.executescript("""
            CREATE TABLE bridge_movie_genre (movie_id TEXT, genre TEXT);
            CREATE TABLE fact_review (movie_id TEXT);
            CREATE TABLE dim_person (person_id TEXT, canonical_name TEXT);
            CREATE TABLE bridge_movie_person (movie_id TEXT, person_id TEXT, role TEXT, billing_order INTEGER);
            INSERT INTO dim_person VALUES ('a','A'),('b','B'),('c','C'),('x','A');
            INSERT INTO bridge_movie_genre VALUES ('m1','Action'),('m2','Action'),('m3','Drama'),('m4','Action');
            INSERT INTO fact_review VALUES ('m1'),('m1'),('m2'),('m3'),('m3'),('m3'),(NULL);
            INSERT INTO bridge_movie_person VALUES
                ('m1','b','cast',3), ('m1','a','cast',3), ('m1','c','cast',9),
                ('m1','x','director',1),
                ('m2','b','cast',1), ('m2','a','cast',2),
                ('m3','a','cast',1), ('m3','b','cast',2), ('m3','c','cast',3),
                ('m4','a','cast',1), ('m4','b','cast',2), ('m4','c','cast',3);
        """)
        yield con


def run(con, query_id, **params):
    query = BY_ID[query_id]
    return con.execute(query['sqlite'], normalise_params(query, params)).fetchall()


def test_cast_groups_sum_each_shared_films_reviews_once(cast_warehouse):
    assert run(cast_warehouse, 'Q23', genre='Action') == [
        ('a', 'b', 'A', 'B', 2, 3),
        ('a', 'c', 'A', 'C', 1, 2),
        ('b', 'c', 'B', 'C', 1, 2),
    ]
    assert run(cast_warehouse, 'Q24', genre='Action') == [('a', 'b', 'c', 'A', 'B', 'C', 1, 2)]
    assert run(cast_warehouse, 'Q24', genre='Missing') == []


def test_first_billed_counts_tied_cast_order_but_excludes_directors(cast_warehouse):
    assert run(cast_warehouse, 'Q25', name='A') == [(3,)]
    assert run(cast_warehouse, 'Q25', name='B') == [(2,)]
