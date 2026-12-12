# ============================================================================
# Name        : test_queries.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for the rescue queries, the table filter parser and the
#               sort allow-list, including the NoSQL injection attempts they
#               are supposed to stop
# ============================================================================

import re

import pytest

from grazioso import queries


def _rec_nums(collection, query):
    return {d["rec_num"] for d in collection.find(query, {"rec_num": 1})}


# test that each rescue type finds the same dog count the spec queries found in version 1.0
@pytest.mark.parametrize("rescue, expected", [("water", 17), ("mountain", 19), ("disaster", 28)])
def test_rescue_counts(client, rescue, expected):
    assert client.aac.animals.count_documents(queries.rescue_query(rescue)) == expected


# test that breed_tags returns the exact same dogs as the version 1.0 regex
@pytest.mark.parametrize("rescue", ["water", "mountain", "disaster"])
def test_breed_tags_match_legacy_regex(client, rescue):
    animals = client.aac.animals
    assert _rec_nums(animals, queries.rescue_query(rescue)) == \
        _rec_nums(animals, queries.legacy_rescue_query(rescue))


# test that reset is an empty query that returns every record
def test_reset_returns_everything(client):
    assert queries.rescue_query("reset") == {}
    assert client.aac.animals.count_documents(queries.rescue_query("reset")) == 10000


# test that a rescue type that isn't on the allowed list is refused
@pytest.mark.parametrize("bad", ["Water", "", None, "$where", {"$ne": None}, "water; drop"])
def test_unknown_rescue_type_rejected(bad):
    with pytest.raises(ValueError):
        queries.rescue_query(bad)


# test that changing a returned query doesn't change the next one
def test_rescue_query_is_a_copy():
    q = queries.rescue_query("water")
    q["breed_tags"]["$in"].append("Poodle")
    assert "Poodle" not in queries.rescue_query("water")["breed_tags"]["$in"]


# test that the projection hides _id and breed_tags
def test_projection_hides_internal_fields():
    assert queries.TABLE_PROJECTION["_id"] == 0
    assert "breed_tags" not in queries.TABLE_PROJECTION


# test that a text filter is escaped and case-insensitive
def test_contains_filter_is_escaped():
    q = queries.parse_table_filter('{breed} icontains "Lab.*"')
    assert q == {"breed": {"$regex": re.escape("Lab.*"), "$options": "i"}}


# test that a number filter turns into a real comparison, with or without the
# i that dash puts in front of the operator
@pytest.mark.parametrize("text", ["{age_upon_outcome_in_weeks} >= 52",
                                  "{age_upon_outcome_in_weeks} i>= 52",
                                  "{age_upon_outcome_in_weeks} sge 52"])
def test_number_filter(text):
    assert queries.parse_table_filter(text) == {"age_upon_outcome_in_weeks": {"$gte": 52.0}}


# test that two filters are joined with $and
def test_two_filters():
    q = queries.parse_table_filter('{breed} contains Lab && {name} = "Max"')
    assert list(q.keys()) == ["$and"] and len(q["$and"]) == 2


# test that injection attempts and junk in the filter row are refused
@pytest.mark.parametrize("bad", [
    "{$where} contains sleep(1000)",          # operator as a column
    "{password_hash} contains a",              # column that isn't in the table
    "{breed} $regex .*",                       # operator that isn't allowed
    "{age_upon_outcome_in_weeks} > nan",       # not a real number
    "{age_upon_outcome_in_weeks} > abc",
    "{age_upon_outcome_in_weeks} contains 5",  # text operator on a number
    "{breed} > Lab",                           # number operator on text
    "{breed} iicontains Lab",                  # only one prefix letter is allowed
    "breed contains Lab",                      # no braces
    "{breed} contains " + "a" * 61,            # value too long
    " && ".join(["{breed} contains a"] * 9),   # too many parts
    "x" * 501,                                 # whole filter too long
])
def test_bad_filters_rejected(bad):
    with pytest.raises(ValueError):
        queries.parse_table_filter(bad)


# test that a value that looks like an operator is only ever treated as text
def test_operator_text_stays_text(client):
    q = queries.parse_table_filter('{name} = "{\\"$ne\\": null}"')
    assert client.aac.animals.count_documents(q) == 0


# test that only table columns can be sorted and rec_num is always the tiebreak
def test_sort_allow_list():
    sort = queries.table_sort([{"column_id": "breed", "direction": "desc"},
                               {"column_id": "$where", "direction": "asc"},
                               "not a dict"])
    assert sort == [("breed", -1), ("rec_num", 1)]


# test that the pie chart pipeline groups by breed and keeps only the top ten
def test_pie_pipeline(client):
    result = list(client.aac.animals.aggregate(
        queries.breed_pie_pipeline(queries.rescue_query("reset"))))
    assert len(result) == 10
    assert result[0] == {"_id": "Domestic Shorthair Mix", "count": 3009}
    counts = [r["count"] for r in result]
    assert counts == sorted(counts, reverse=True)
