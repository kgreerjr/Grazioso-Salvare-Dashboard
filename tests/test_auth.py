# ============================================================================
# Name        : test_auth.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for dashboard logins - bcrypt hashing, password rules,
#               the generic failure message, and the 5 try / 5 minute lockout
#               using a fake clock so nothing actually waits
# ============================================================================

import pytest

from grazioso.auth import GENERIC_FAILURE, LOCK_SECONDS, MAX_ATTEMPTS, check_password_rules
from tests.conftest import STAFF_PASSWORD, VIEWER_PASSWORD


# test that the right password signs in with the right role
def test_good_login(user_store):
    result = user_store.authenticate("kenny", STAFF_PASSWORD)
    assert result.ok and result.role == "staff"
    assert user_store.authenticate("Trainer ", VIEWER_PASSWORD).role == "viewer"


# test that passwords are stored as bcrypt hashes, never as the password
def test_password_is_hashed(user_store):
    stored = user_store.users.find_one({"username": "kenny"})["password_hash"]
    assert stored.startswith(b"$2b$")
    assert STAFF_PASSWORD.encode() not in stored


# test that two users with the same password get different hashes (salted)
def test_hashes_are_salted(user_store):
    user_store.create_user("kenny2", STAFF_PASSWORD, "viewer")
    a = user_store.users.find_one({"username": "kenny"})["password_hash"]
    b = user_store.users.find_one({"username": "kenny2"})["password_hash"]
    assert a != b


# test that a wrong password and a wrong username get the exact same message
def test_same_message_for_both_failures(user_store):
    assert user_store.authenticate("kenny", "wrong password here!!").message == GENERIC_FAILURE
    assert user_store.authenticate("nobody", "wrong password here!!").message == GENERIC_FAILURE


# test that junk input fails like any other wrong login
@pytest.mark.parametrize("username, password", [
    ("", ""), ("kenny", None), ({"$ne": None}, STAFF_PASSWORD),
    ("kenny", "x" * 65), ("kenny", "é" * 40), ("k" * 40, STAFF_PASSWORD),
])
def test_junk_login(user_store, username, password):
    result = user_store.authenticate(username, password)
    assert not result.ok and result.message == GENERIC_FAILURE


# test that the account locks after 5 wrong tries, even with the right password
def test_lockout(user_store):
    for _ in range(MAX_ATTEMPTS):
        assert not user_store.authenticate("kenny", "wrong password here!!").ok
    result = user_store.authenticate("kenny", STAFF_PASSWORD)
    assert not result.ok and "Try again in 5 min" in result.message


# test that the lock ends after 5 minutes and the right password works again
def test_lock_expires(user_store, clock):
    for _ in range(MAX_ATTEMPTS):
        user_store.authenticate("kenny", "wrong password here!!")
    clock.now += LOCK_SECONDS + 1
    assert user_store.authenticate("kenny", STAFF_PASSWORD).ok


# test that a good login resets the failed count
def test_success_resets_count(user_store):
    for _ in range(MAX_ATTEMPTS - 1):
        user_store.authenticate("kenny", "wrong password here!!")
    assert user_store.authenticate("kenny", STAFF_PASSWORD).ok
    assert user_store.users.find_one({"username": "kenny"})["failed_attempts"] == 0


# test that the password rules match the CS 360 enhancement (15 to 64, no composition rules)
def test_password_rules():
    assert check_password_rules("a" * 14)
    assert check_password_rules("a" * 65)
    assert check_password_rules("𝔞" * 20)  # 80 bytes, past bcrypt's 72 byte limit
    assert check_password_rules("kennygreer12345", "kennygreer12345")
    assert check_password_rules("all lowercase no digits") == []


# test that bad usernames, roles and duplicates are refused
@pytest.mark.parametrize("username, role", [
    ("ab", "viewer"), ("has space", "viewer"), ("$where", "viewer"),
    ("newuser", "admin"), ("kenny", "viewer"),
])
def test_create_user_rejects(user_store, username, role):
    with pytest.raises(ValueError):
        user_store.create_user(username, "a perfectly fine password", role)


# test that get_role reads the current role from the database
def test_role_change_is_immediate(user_store):
    assert user_store.get_role("kenny") == "staff"
    user_store.users.update_one({"username": "kenny"}, {"$set": {"role": "viewer"}})
    assert user_store.get_role("kenny") == "viewer"
    assert user_store.get_role("nobody") is None
