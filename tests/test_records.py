# ============================================================================
# Name        : test_records.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for the breed_tags migration helper, the CSV import and
#               the checks on a new record typed in by staff
# ============================================================================

from datetime import datetime

import pytest

from grazioso.records import breed_tags, build_new_record, record_from_csv_row

GOOD_FORM = {"animal_id": "a123456", "name": "Rex", "animal_type": "Dog",
             "breed": "German Shepherd Mix", "color": "Black/Tan",
             "sex_upon_outcome": "Intact Male", "age_upon_outcome_in_weeks": 60,
             "outcome_type": "Adoption", "location_lat": 30.5, "location_long": -97.5}


# test that a mixed breed splits into each breed
def test_breed_tags_split():
    assert breed_tags("German Shepherd/Labrador Retriever") == ["German Shepherd", "Labrador Retriever"]


# test that a Mix keeps its full name and also gets the plain breed
def test_breed_tags_mix():
    assert breed_tags("Labrador Retriever Mix") == ["Labrador Retriever Mix", "Labrador Retriever"]


# test that "Labrador Retriever/Chow Chow" is not tagged as a Labrador Retriever Mix,
# the version 1.0 comment said the regex matched this but it never did
def test_lab_chow_is_not_lab_mix():
    assert "Labrador Retriever Mix" not in breed_tags("Labrador Retriever/Chow Chow")


# test that breed_tags handles junk without crashing
@pytest.mark.parametrize("value", [None, "", "/", 42])
def test_breed_tags_junk(value):
    assert breed_tags(value) == []


# test that every csv row imports with numbers stored as numbers
def test_csv_import(csv_records):
    assert len(csv_records) == 10000
    first = csv_records[0]
    assert first["rec_num"] == 1
    assert isinstance(first["location_lat"], float)
    assert isinstance(first["age_upon_outcome_in_weeks"], float)
    assert first["breed_tags"] == ["Domestic Shorthair Mix", "Domestic Shorthair"]


# test that a good staff form builds a full record
def test_good_record():
    record, errors = build_new_record(GOOD_FORM, 10001, now=datetime(2026, 11, 28, 12, 0, 0))
    assert errors == []
    assert record["animal_id"] == "A123456"
    assert record["rec_num"] == 10001
    assert record["breed_tags"] == ["German Shepherd Mix", "German Shepherd"]
    assert record["age_upon_outcome"] == "1 year"
    assert record["datetime"] == "2026-11-28 12:00:00"


# test that each bad field is caught with its own message
@pytest.mark.parametrize("field, value", [
    ("animal_id", "123456"), ("animal_id", "A12345"), ("animal_type", "Dragon"),
    ("sex_upon_outcome", "Male"), ("outcome_type", ""), ("breed", ""),
    ("breed", "x" * 101), ("breed", "<script>alert(1)</script>"), ("name", "Rex\x1b[2J"),
    ("age_upon_outcome_in_weeks", -1), ("age_upon_outcome_in_weeks", "nan"),
    ("age_upon_outcome_in_weeks", "ten"), ("location_lat", 45.0), ("location_long", None),
    ("breed", {"$gt": ""}),
])
def test_bad_record(field, value):
    form = dict(GOOD_FORM, **{field: value})
    record, errors = build_new_record(form, 10001)
    assert record is None and errors
