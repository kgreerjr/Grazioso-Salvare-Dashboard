# ============================================================================
# Name        : test_animal_shelter.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for the version 2.0 CRUD module - paging, projections,
#               counting, aggregation, the record counter, and the guards on
#               update and delete
# ============================================================================

import mongomock
import pytest
from pymongo.errors import ServerSelectionTimeoutError

from grazioso import queries
from grazioso.animal_shelter import MAX_PAGE, AnimalShelter, DatabaseError


# test that read sends back one page with only the projected fields
def test_read_page_and_projection(shelter):
    rows = shelter.read({}, queries.TABLE_PROJECTION, skip=20, limit=10, sort=[("rec_num", 1)])
    assert [r["rec_num"] for r in rows] == list(range(21, 31))
    assert "_id" not in rows[0] and "breed_tags" not in rows[0]


# test that a huge limit is capped so the whole collection can't be pulled at once
def test_read_limit_capped(shelter):
    assert len(shelter.read({}, limit=1_000_000)) == MAX_PAGE


# test that a negative skip is treated as the first page
def test_read_negative_skip(shelter):
    assert shelter.read({}, skip=-5, limit=1, sort=[("rec_num", 1)])[0]["rec_num"] == 1


# test that read refuses a query that isn't a dictionary
@pytest.mark.parametrize("bad", [None, "{}", ["$where"]])
def test_read_bad_query(shelter, bad):
    with pytest.raises(ValueError):
        shelter.read(bad)


# test that count matches the rescue filter without reading the records
def test_count(shelter):
    assert shelter.count(queries.rescue_query("water")) == 17


# test that next_record_number goes up by one each time
def test_next_record_number(shelter):
    assert shelter.next_record_number() == 10001
    assert shelter.next_record_number() == 10002


# test that create saves a record and refuses an empty one
def test_create(shelter):
    assert shelter.create({"rec_num": 20000, "animal_id": "A000001"}) is True
    assert shelter.count({"rec_num": 20000}) == 1
    with pytest.raises(ValueError):
        shelter.create({})


# test that update with an empty query is refused instead of changing every record
def test_update_needs_query(shelter):
    with pytest.raises(ValueError):
        shelter.update({}, {"outcome_type": "Adoption"})
    assert shelter.count({"outcome_type": "Adoption"}) == 4242


# test that update adds $set and returns how many changed
def test_update(shelter):
    assert shelter.update({"rec_num": 1}, {"outcome_type": "Adoption"}) == 1
    assert shelter.read({"rec_num": 1})[0]["outcome_type"] == "Adoption"


# test that delete with an empty query is refused
def test_delete_needs_query(shelter):
    with pytest.raises(ValueError):
        shelter.delete({})
    assert shelter.count({}) == 10000


# test that the audit log records who made a change
def test_audit(shelter, client):
    shelter.audit("kenny", "create", 10001)
    entry = client.aac.audit_log.find_one()
    assert entry["username"] == "kenny" and entry["rec_num"] == 10001


# test that a bad connection fails right away with DatabaseError,
# version 1.0 didn't find out until the first query
def test_bad_connection_fails_fast():
    with pytest.raises(DatabaseError):
        AnimalShelter("mongodb://nobody:wrong@127.0.0.1:1/?authSource=aac", timeout_ms=200)


# test that a driver error during a query becomes DatabaseError instead of an empty list
def test_query_error_raises(shelter, monkeypatch):
    def broken(*args, **kwargs):
        raise ServerSelectionTimeoutError("down")
    monkeypatch.setattr(shelter.collection, "count_documents", broken)
    with pytest.raises(DatabaseError):
        shelter.count({})


# test that the constructor needs a uri or a client
def test_needs_uri_or_client():
    with pytest.raises(ValueError):
        AnimalShelter()
    assert AnimalShelter(client=mongomock.MongoClient()).collection.name == "animals"
