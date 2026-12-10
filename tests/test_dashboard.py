# ============================================================================
# Name        : test_dashboard.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for DashboardService - one page of the table, the pie
#               chart counts, and the staff actions with their role checks
# ============================================================================

import pytest

from grazioso.animal_shelter import DatabaseError
from grazioso.dashboard import DB_DOWN, DashboardService
from tests.test_records import GOOD_FORM


@pytest.fixture
def service(shelter, user_store):
    return DashboardService(shelter, user_store)


# test that the table gets one page of the water rescue dogs and the right page count
def test_table_page(service):
    rows, page_count, message = service.table_page("water", 0, 10, [], "")
    assert len(rows) == 10 and page_count == 2 and message == "17 dogs match"
    rows, _, _ = service.table_page("water", 1, 10, [], "")
    assert len(rows) == 7


# test that a page past the end drops back to the last page instead of coming back empty
def test_page_past_end(service):
    rows, page_count, _ = service.table_page("water", 9, 10, [], "")
    assert page_count == 2 and len(rows) == 7


# test that the table filter row narrows the rescue results on the server
def test_filter_row(service):
    _, _, message = service.table_page("disaster", 0, 10, [], "{breed} contains rottweiler")
    assert message == "6 dogs match"


# test that sorting happens on the server across all pages
def test_sort(service):
    rows, _, _ = service.table_page("reset", 0, 10,
                                    [{"column_id": "age_upon_outcome_in_weeks", "direction": "desc"}], "")
    assert rows[0]["age_upon_outcome_in_weeks"] == pytest.approx(1077.21, abs=0.01)


# test that a bad filter shows a message instead of running anything
def test_bad_filter_message(service):
    assert service.table_page("$where", 0, 10, [], "") == ([], 1, "That filter is not available")
    assert service.table_page("reset", 0, 10, [], "{password_hash} contains a")[2] == \
        "That column can't be filtered"


# test that a database failure shows a message instead of an empty table
def test_database_down(service, monkeypatch):
    def down(*args):
        raise DatabaseError("down")
    monkeypatch.setattr(service.shelter, "count", down)
    assert service.table_page("reset", 0, 10, [], "") == ([], 1, DB_DOWN)


# test that the pie chart counts come from the aggregation pipeline
def test_breed_counts(service):
    counts, message = service.breed_counts("water", "")
    assert message == "" and counts == [{"_id": "Labrador Retriever Mix", "count": 17}]


# test that staff can add a record, it gets the next number, and it's audited
def test_staff_add_record(service, client):
    message, saved = service.add_record("kenny", GOOD_FORM)
    assert saved and message == "Saved record 10001 for A123456."
    assert client.aac.animals.count_documents({"rec_num": 10001}) == 1
    assert client.aac.audit_log.find_one({"rec_num": 10001})["username"] == "kenny"


# test that a viewer can't add a record even by calling the callback directly
def test_viewer_cannot_add(service, client):
    message, saved = service.add_record("trainer", GOOD_FORM)
    assert not saved and message == "Only staff can add records."
    assert client.aac.animals.count_documents({}) == 10000


# test that losing the staff role takes effect on the very next action
def test_demoted_staff_cannot_add(service, user_store):
    user_store.users.update_one({"username": "kenny"}, {"$set": {"role": "viewer"}})
    assert service.add_record("kenny", GOOD_FORM) == ("Only staff can add records.", False)


# test that a bad record is refused with the reason
def test_staff_bad_record(service):
    message, saved = service.add_record("kenny", dict(GOOD_FORM, animal_id="nope"))
    assert not saved and "Animal ID" in message


# test that staff can change an outcome and it's audited
def test_staff_update_outcome(service, client):
    message, saved = service.update_outcome("kenny", 1, "Adoption")
    assert saved and message == "Record 1 outcome changed to Adoption."
    assert client.aac.animals.find_one({"rec_num": 1})["outcome_type"] == "Adoption"
    assert client.aac.audit_log.count_documents({"rec_num": 1}) == 1


# test that a viewer can't change an outcome
def test_viewer_cannot_update(service, client):
    assert service.update_outcome("trainer", 1, "Adoption")[1] is False
    assert client.aac.animals.find_one({"rec_num": 1})["outcome_type"] == "Transfer"


# test that the record number and outcome from the browser are checked before use
@pytest.mark.parametrize("rec_num, outcome", [
    ({"$gt": 0}, "Adoption"), ("1", "Adoption"), (-1, "Adoption"), (1.5, "Adoption"),
    (True, "Adoption"), (1, "Stolen"), (1, {"$set": {"breed": "x"}}),
])
def test_update_rejects_bad_values(service, client, rec_num, outcome):
    assert service.update_outcome("kenny", rec_num, outcome)[1] is False
    assert client.aac.animals.count_documents({"outcome_type": "Adoption"}) == 4242
