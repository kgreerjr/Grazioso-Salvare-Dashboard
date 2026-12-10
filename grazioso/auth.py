# ============================================================================
# Name        : auth.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Dashboard logins with two roles. Viewers (the trainers) can
#               search and chart the data, staff can also add records and change
#               outcomes. Passwords are hashed with bcrypt (cost 12, its own salt
#               per password) and stored in the app_users collection. The rules
#               match my CS 360 enhancement on purpose - 15 to 64 characters per
#               NIST SP 800-63B-4, no composition rules, the same message for a
#               wrong username or a wrong password, and a 5 minute lock after
#               5 wrong tries in a row
# ============================================================================

import re
import time
from dataclasses import dataclass

import bcrypt
from pymongo import ReturnDocument

ROLES = ("viewer", "staff")

MIN_PASSWORD = 15
MAX_PASSWORD = 64
# bcrypt only uses the first 72 bytes, so anything longer would be cut off
# without telling anyone (newer bcrypt versions raise an error instead)
MAX_PASSWORD_BYTES = 72

MAX_ATTEMPTS = 5
LOCK_SECONDS = 5 * 60
BCRYPT_ROUNDS = 12

USERNAME_PATTERN = re.compile(r"^[a-z0-9._-]{3,32}$")

GENERIC_FAILURE = "Incorrect username or password."

# hashed once at startup and checked against when a username doesn't exist, so
# a wrong username takes as long as a wrong password and the timing doesn't
# give away which usernames are real
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password-for-timing", bcrypt.gensalt(BCRYPT_ROUNDS))


@dataclass
class AuthResult:
    ok: bool
    message: str
    username: str = ""
    role: str = ""


def normalize_username(username):
    # anything that isn't text (like {"$ne": null} from a crafted request) becomes ""
    if not isinstance(username, str):
        return ""
    return username.strip().lower()


def check_password_rules(password, username=""):
    # returns a list of problems, empty means the password is fine
    problems = []
    if not isinstance(password, str):
        return ["Password is required"]
    if len(password) < MIN_PASSWORD:
        problems.append("Password must be at least %d characters" % MIN_PASSWORD)
    if len(password) > MAX_PASSWORD:
        problems.append("Password must be %d characters or fewer" % MAX_PASSWORD)
    elif len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        problems.append("Password is too long once encoded, use fewer special characters")
    if username and password.lower() == normalize_username(username):
        problems.append("Password can't be the same as the username")
    return problems


class UserStore(object):

    # clock is passed in so the lockout tests can move time forward instead of waiting
    def __init__(self, collection, clock=time.time):
        self.users = collection
        self.clock = clock

    def create_indexes(self):
        # unique so two accounts can never share a username
        self.users.create_index("username", unique=True)

    def create_user(self, username, password, role):
        username = normalize_username(username)
        if not USERNAME_PATTERN.match(username):
            raise ValueError("Username must be 3 to 32 lowercase letters, numbers, . _ or -")
        if role not in ROLES:
            raise ValueError("Role must be viewer or staff")
        problems = check_password_rules(password, username)
        if problems:
            raise ValueError("; ".join(problems))
        if self.users.find_one({"username": username}, {"_id": 1}):
            raise ValueError("That username is already taken")

        password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(BCRYPT_ROUNDS))
        self.users.insert_one({
            "username": username,
            "password_hash": password_hash,
            "role": role,
            "failed_attempts": 0,
            "locked_until": 0,
        })

    def get_role(self, username):
        # read the role fresh from the database, so taking staff away from
        # someone works right away instead of when their cookie expires
        user = self.users.find_one({"username": normalize_username(username)}, {"role": 1})
        return user["role"] if user and user.get("role") in ROLES else None

    def authenticate(self, username, password):
        username = normalize_username(username)
        now = self.clock()

        # anything that couldn't be a real login still goes through bcrypt once
        if (not USERNAME_PATTERN.match(username) or not isinstance(password, str)
                or len(password) > MAX_PASSWORD
                or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES):
            bcrypt.checkpw(b"x", _DUMMY_HASH)
            return AuthResult(False, GENERIC_FAILURE)

        user = self.users.find_one({"username": username})
        if user is None:
            bcrypt.checkpw(password.encode("utf-8"), _DUMMY_HASH)
            return AuthResult(False, GENERIC_FAILURE)

        locked_until = user.get("locked_until", 0) or 0
        if locked_until > now:
            minutes = int((locked_until - now + 59) // 60)
            return AuthResult(False, "Too many attempts. Try again in %d min." % minutes)

        # a lock that has run out starts the count over
        if locked_until:
            self.users.update_one({"_id": user["_id"]},
                                  {"$set": {"failed_attempts": 0, "locked_until": 0}})

        # checkpw compares in constant time
        if bcrypt.checkpw(password.encode("utf-8"), user["password_hash"]):
            self.users.update_one({"_id": user["_id"]},
                                  {"$set": {"failed_attempts": 0, "locked_until": 0}})
            return AuthResult(True, "", username, user.get("role", "viewer"))

        # $inc on the server so two wrong tries at the same time both count
        updated = self.users.find_one_and_update(
            {"_id": user["_id"]}, {"$inc": {"failed_attempts": 1}},
            return_document=ReturnDocument.AFTER)
        attempts = (updated or {}).get("failed_attempts", MAX_ATTEMPTS)
        if attempts >= MAX_ATTEMPTS:
            self.users.update_one({"_id": user["_id"]},
                                  {"$set": {"locked_until": now + LOCK_SECONDS}})
        return AuthResult(False, GENERIC_FAILURE)
