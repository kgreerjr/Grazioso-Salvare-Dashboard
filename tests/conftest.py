# ============================================================================
# Name        : conftest.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Shared pytest fixtures. mongomock stands in for MongoDB so the
#               tests run anywhere with no server, loaded with the same 10,000
#               shelter records the real database gets. The things mongomock
#               can't do (users and roles, the $jsonSchema validator, explain)
#               are checked against real MongoDB by manage.py verify and explain
# ============================================================================

import csv
import os
import sys

import mongomock
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grazioso import auth  # noqa: E402
from grazioso.animal_shelter import AnimalShelter  # noqa: E402
from grazioso.auth import UserStore  # noqa: E402
from grazioso.config import Settings  # noqa: E402
from grazioso.records import record_from_csv_row  # noqa: E402

CSV_PATH = os.path.join(ROOT, "data", "aac_shelter_outcomes.csv")

STAFF_PASSWORD = "correct horse battery staple"
VIEWER_PASSWORD = "trainers only see the data"


@pytest.fixture(scope="session")
def csv_records():
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return [record_from_csv_row(row) for row in csv.DictReader(f)]


@pytest.fixture
def client(csv_records):
    client = mongomock.MongoClient()
    client["aac"]["animals"].insert_many([dict(r) for r in csv_records])
    client["aac"]["counters"].insert_one({"_id": "rec_num", "value": 10000})
    return client


@pytest.fixture
def shelter(client):
    return AnimalShelter(client=client)


@pytest.fixture(autouse=True)
def fast_bcrypt(monkeypatch):
    # cost 4 instead of 12 so the tests don't spend minutes hashing,
    # the code path is exactly the same
    monkeypatch.setattr(auth, "BCRYPT_ROUNDS", 4)


class FakeClock(object):
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def user_store(client, clock):
    store = UserStore(client["aac"]["app_users"], clock=clock)
    store.create_indexes()
    store.create_user("kenny", STAFF_PASSWORD, "staff")
    store.create_user("trainer", VIEWER_PASSWORD, "viewer")
    return store


@pytest.fixture
def settings():
    return Settings(mongo_uri="mongodb://unused", db_name="aac", collection="animals",
                    secret_key="x" * 40, cookie_secure=False, session_minutes=30,
                    host="127.0.0.1", port=8050, debug=False)
