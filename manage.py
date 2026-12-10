# ============================================================================
# Name        : manage.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Database setup and checks for the dashboard, run from the
#               command line. setup imports the shelter data, runs the breed_tags
#               migration, turns on the $jsonSchema validator, builds the indexes
#               and creates the least-privilege database user the app signs in
#               with. add-user makes dashboard logins, verify proves the security
#               settings actually hold, and explain compares the version 1.0
#               query against the new one with explain("executionStats")
#
#               python manage.py setup | add-user | verify | explain
# ============================================================================

import argparse
import csv
import getpass
import json
import os
import secrets
import statistics
import sys
import time

from pymongo import ASCENDING, MongoClient, UpdateOne
from pymongo.errors import OperationFailure, PyMongoError, WriteError

from grazioso import queries
from grazioso.animal_shelter import DatabaseError
from grazioso.config import ConfigError, build_mongo_uri, load_settings
from grazioso.records import ANIMAL_SCHEMA, breed_tags, record_from_csv_row

HERE = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(HERE, "data", "aac_shelter_outcomes.csv")

APP_ROLE = "aacDashboard"
DEFAULT_APP_USER = "aac_app"

# equality fields first, then the multikey breed tags, then the age range -
# MongoDB's equality, sort, range rule for compound indexes
RESCUE_INDEX = [("animal_type", ASCENDING), ("sex_upon_outcome", ASCENDING),
                ("breed_tags", ASCENDING), ("age_upon_outcome_in_weeks", ASCENDING)]
RESCUE_INDEX_NAME = "rescue_filter"

# everything the dashboard needs and nothing else - no remove, no drop, no
# createIndex, and only insert on the audit log so history can't be rewritten
APP_PRIVILEGES = [
    {"resource": {"db": "aac", "collection": "animals"}, "actions": ["find", "insert", "update"]},
    {"resource": {"db": "aac", "collection": "app_users"}, "actions": ["find", "insert", "update"]},
    {"resource": {"db": "aac", "collection": "counters"}, "actions": ["find", "insert", "update"]},
    {"resource": {"db": "aac", "collection": "audit_log"}, "actions": ["insert"]},
]


def env_or_prompt(name, prompt, secret=False):
    value = os.environ.get(name, "").strip()
    if value:
        return value
    return getpass.getpass(prompt) if secret else input(prompt).strip()


def admin_client():
    # the admin login is only used by this script and is never saved anywhere
    host = os.environ.get("GS_MONGO_HOST", "localhost")
    port = int(os.environ.get("GS_MONGO_PORT", "27017"))
    user = env_or_prompt("GS_ADMIN_USER", "MongoDB admin username: ")
    # GS_ADMIN_PASSWORD only ever lives in the terminal session (read -s, then
    # unset), it never goes in .env
    password = env_or_prompt("GS_ADMIN_PASSWORD", "MongoDB admin password: ", secret=True)
    client = MongoClient(build_mongo_uri(user, password, host, port, "admin"),
                         serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    return client, host, port


def auth_is_enforced(host, port):
    # try reading with no username at all, this has to fail or the database
    # users don't protect anything
    client = MongoClient(host, port, serverSelectionTimeoutMS=3000)
    try:
        client["aac"].list_collection_names()
        return False
    except OperationFailure:
        return True
    finally:
        client.close()


def import_csv(collection):
    if collection.estimated_document_count() > 0:
        print("  animals already has %d records, skipping import" % collection.count_documents({}))
        return
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        # imported without breed_tags, the same shape as the version 1.0
        # database, so step 2 runs the migration on it like a real upgrade
        records = [record_from_csv_row(row, with_tags=False) for row in csv.DictReader(f)]
    collection.insert_many(records)
    print("  imported %d records from %s" % (len(records), os.path.basename(CSV_PATH)))


def migrate_breed_tags(collection):
    # one-time migration - add breed_tags to every record that doesn't have it
    ops = [UpdateOne({"_id": doc["_id"]}, {"$set": {"breed_tags": breed_tags(doc.get("breed"))}})
           for doc in collection.find({"breed_tags": {"$exists": False}}, {"breed": 1})]
    if ops:
        collection.bulk_write(ops, ordered=False)
    print("  added breed_tags to %d records" % len(ops))

    # the new query has to return the exact same dogs as the version 1.0 regex
    for rescue in queries.RESCUE_TYPES:
        old = {d["rec_num"] for d in collection.find(queries.legacy_rescue_query(rescue), {"rec_num": 1})}
        new = {d["rec_num"] for d in collection.find(queries.rescue_query(rescue), {"rec_num": 1})}
        status = "same dogs" if old == new else "DIFFERENT - check breed_tags"
        print("  %-9s regex %3d  breed_tags %3d  %s" % (rescue, len(old), len(new), status))
        if old != new:
            raise SystemExit("migration check failed for %s" % rescue)


def apply_validator(database):
    # moderate means new records and records that are already valid have to
    # pass, older records that were already broken can still be read
    database.command("collMod", "animals", validator=ANIMAL_SCHEMA,
                     validationLevel="moderate", validationAction="error")
    bad = database["animals"].count_documents({"$nor": [ANIMAL_SCHEMA]})
    print("  $jsonSchema validator on, %d existing record(s) don't pass it" % bad)
    for doc in database["animals"].find({"$nor": [ANIMAL_SCHEMA]},
                                        {"_id": 0, "rec_num": 1, "animal_id": 1,
                                         "age_upon_outcome_in_weeks": 1}).limit(5):
        print("    %s" % doc)


def create_indexes(database):
    animals = database["animals"]
    animals.create_index(RESCUE_INDEX, name=RESCUE_INDEX_NAME)
    animals.create_index("rec_num", unique=True, name="rec_num_unique")
    database["app_users"].create_index("username", unique=True, name="username_unique")

    # start the record counter at the highest record number already used
    top = animals.find_one(sort=[("rec_num", -1)], projection={"rec_num": 1})
    database["counters"].update_one({"_id": "rec_num"},
                                    {"$max": {"value": int(top["rec_num"]) if top else 0}},
                                    upsert=True)
    print("  indexes: %s" % ", ".join(sorted(animals.index_information())))


def create_app_user(database):
    existing = database.command("rolesInfo", APP_ROLE)["roles"]
    if existing:
        database.command("updateRole", APP_ROLE, privileges=APP_PRIVILEGES, roles=[])
    else:
        database.command("createRole", APP_ROLE, privileges=APP_PRIVILEGES, roles=[])

    username = os.environ.get("GS_MONGO_USER", "").strip() or DEFAULT_APP_USER
    # use the password already in .env so the database user and the app can't
    # end up with two different passwords, only ask if .env doesn't have one
    password = os.environ.get("GS_MONGO_PASSWORD", "").strip()
    if password:
        print("  using GS_MONGO_PASSWORD from .env")
    else:
        password = getpass.getpass("New password for database user %s (Enter to generate one): "
                                   % username)
    generated = not password
    if generated:
        password = secrets.token_urlsafe(24)
    elif len(password) < 20:
        raise SystemExit("use at least 20 characters for the database password")

    if database.command("usersInfo", username)["users"]:
        database.command("updateUser", username, pwd=password, roles=[APP_ROLE])
    else:
        database.command("createUser", username, pwd=password, roles=[APP_ROLE])
    print("  database user %s has role %s" % (username, APP_ROLE))
    if generated:
        # shown once so it can go into .env, it isn't stored anywhere by this script
        print("  put this in .env as GS_MONGO_PASSWORD (shown once): %s" % password)


def cmd_setup(_args):
    client, host, port = admin_client()
    if not auth_is_enforced(host, port):
        raise SystemExit("MongoDB is not enforcing authorization, so anyone on this machine can "
                         "read and delete everything. Turn on security.authorization in "
                         "mongod.conf (see README) and run setup again.")
    database = client["aac"]
    print("1. import");      import_csv(database["animals"])
    print("2. migration");   migrate_breed_tags(database["animals"])
    print("3. validator");   apply_validator(database)
    print("4. indexes");     create_indexes(database)
    print("5. app user");    create_app_user(database)
    print("setup done")


def cmd_add_user(args):
    from grazioso.animal_shelter import AnimalShelter
    from grazioso.auth import UserStore, check_password_rules

    settings = load_settings()
    shelter = AnimalShelter(settings.mongo_uri, settings.db_name, settings.collection)
    store = UserStore(shelter.database["app_users"])

    username = args.username or input("Dashboard username: ").strip()
    role = args.role
    while True:
        password = getpass.getpass("Password (15 to 64 characters): ")
        problems = check_password_rules(password, username)
        if problems:
            print("  " + "; ".join(problems))
            continue
        if getpass.getpass("Password again: ") != password:
            print("  the passwords didn't match")
            continue
        break
    store.create_user(username, password, role)
    print("created %s (%s)" % (username.lower(), role))


def _expect_denied(label, action):
    # runs something the app user should NOT be allowed to do
    try:
        action()
    except OperationFailure as e:
        if e.code == 13:  # Unauthorized
            print("  PASS  %s - refused (Unauthorized)" % label)
            return True
        print("  FAIL  %s - failed for another reason: %s" % (label, e.code))
        return False
    print("  FAIL  %s - it was allowed" % label)
    return False


def cmd_verify(_args):
    settings = load_settings()
    admin, host, port = admin_client()
    app = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=5000)
    animals = app["aac"]["animals"]
    results = []

    print("authentication")
    enforced = auth_is_enforced(host, port)
    print("  %s  a connection with no login can't read the aac database" % ("PASS" if enforced else "FAIL"))
    results.append(enforced)
    if not enforced:
        raise SystemExit("authorization is off, so the rest of the checks don't mean anything yet")

    print("least privilege (signed in as the app user)")
    results.append(animals.count_documents({}) > 0)
    print("  %s  can read animals" % ("PASS" if results[-1] else "FAIL"))
    results.append(_expect_denied("delete from animals",
                                  lambda: animals.delete_many({"rec_num": -1})))
    results.append(_expect_denied("drop a collection",
                                  lambda: app["aac"].command("drop", "verify_does_not_exist")))
    results.append(_expect_denied("create an index",
                                  lambda: animals.create_index("color", name="verify_tmp")))
    results.append(_expect_denied("read the admin database",
                                  lambda: app["admin"]["system.users"].find_one()))
    results.append(_expect_denied("change the audit log",
                                  lambda: app["aac"]["audit_log"].update_many(
                                      {"rec_num": -1}, {"$set": {"action": "x"}})))

    print("schema validation")
    bad_records = {
        "missing fields and a list for animal_id": {"rec_num": -100, "animal_id": ["A000000"],
                                                    "animal_type": "Dog"},
        "unknown animal type": {"rec_num": -101, "animal_id": "A000001", "animal_type": "Dragon",
                                "breed": "x", "breed_tags": ["x"], "sex_upon_outcome": "Unknown",
                                "age_upon_outcome_in_weeks": 10.0, "outcome_type": "Adoption",
                                "location_lat": 30.5, "location_long": -97.5},
        "negative age": {"rec_num": -102, "animal_id": "A000002", "animal_type": "Dog",
                         "breed": "x", "breed_tags": ["x"], "sex_upon_outcome": "Unknown",
                         "age_upon_outcome_in_weeks": -3.0, "outcome_type": "Adoption",
                         "location_lat": 30.5, "location_long": -97.5},
    }
    for label, doc in bad_records.items():
        try:
            animals.insert_one(doc)
            print("  FAIL  %s - it was saved" % label)
            results.append(False)
        except WriteError as e:
            ok = e.code == 121  # DocumentValidationFailure
            print("  %s  %s - rejected by the validator" % ("PASS" if ok else "FAIL", label))
            results.append(ok)
    # clean up as admin in case anything got through
    admin["aac"]["animals"].delete_many({"rec_num": {"$lt": 0}})

    passed = sum(1 for r in results if r)
    print("%d of %d checks passed" % (passed, len(results)))
    sys.exit(0 if passed == len(results) else 1)


def _stats(collection, query, hint=None, runs=200):
    cursor = collection.find(query, {"_id": 0, "rec_num": 1})
    if hint:
        cursor = cursor.hint(hint)
    plan = cursor.explain()
    stats = plan["executionStats"]
    winning = plan["queryPlanner"]["winningPlan"]
    # newer servers wrap the plan in queryPlan when they use the slot based engine
    winning = winning.get("queryPlan", winning)

    # walk down to the stage that actually reads the data
    stage = winning
    while "inputStage" in stage:
        stage = stage["inputStage"]

    # executionTimeMillis is whole milliseconds, so time a lot of runs instead
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        c = collection.find(query, {"_id": 0, "rec_num": 1})
        if hint:
            c = c.hint(hint)
        list(c)
        times.append((time.perf_counter() - start) * 1000)

    return {"stage": stage.get("stage"), "returned": stats["nReturned"],
            "keys": stats["totalKeysExamined"], "docs": stats["totalDocsExamined"],
            "median_ms": round(statistics.median(times), 3)}


def cmd_explain(_args):
    settings = load_settings()
    app = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=5000)
    animals = app[settings.db_name][settings.collection]
    total = animals.count_documents({})

    rows = []
    for rescue in queries.RESCUE_TYPES:
        # version 1.0 had no index at all, $natural forces that same full scan
        rows.append((rescue, "v1.0 regex, no index",
                     _stats(animals, queries.legacy_rescue_query(rescue), hint=[("$natural", 1)])))
        rows.append((rescue, "v1.0 regex, new index",
                     _stats(animals, queries.legacy_rescue_query(rescue))))
        rows.append((rescue, "v2.0 breed_tags, new index",
                     _stats(animals, queries.rescue_query(rescue))))

    header = "| Rescue | Query | Stage | Returned | Keys examined | Docs examined | Median ms |"
    lines = ["# explain() results", "",
             "%d records in %s.%s, MongoDB %s, %d timed runs per query" % (
                 total, settings.db_name, settings.collection,
                 app.server_info().get("version"), 200), "",
             header, "|---|---|---|---|---|---|---|"]
    for rescue, label, s in rows:
        lines.append("| %s | %s | %s | %d | %d | %d | %.3f |" % (
            rescue, label, s["stage"], s["returned"], s["keys"], s["docs"], s["median_ms"]))
    report = "\n".join(lines) + "\n"
    print(report)

    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "explain_results.md"), "w", encoding="utf-8") as f:
        f.write(report)
    with open(os.path.join(HERE, "results", "explain_results.json"), "w", encoding="utf-8") as f:
        json.dump([{"rescue": r, "query": q, **s} for r, q, s in rows], f, indent=2)
    print("saved results/explain_results.md")


def main():
    parser = argparse.ArgumentParser(description="Grazioso Salvare database tools")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="import data, migrate, validator, indexes, app database user")
    add = sub.add_parser("add-user", help="create a dashboard login")
    add.add_argument("--username")
    add.add_argument("--role", choices=["viewer", "staff"], default="viewer")
    sub.add_parser("verify", help="check authentication, privileges and the validator")
    sub.add_parser("explain", help="compare the old and new rescue queries")
    args = parser.parse_args()

    commands = {"setup": cmd_setup, "add-user": cmd_add_user,
                "verify": cmd_verify, "explain": cmd_explain}
    try:
        commands[args.command](args)
    except ConfigError as e:
        raise SystemExit("config: %s" % e)
    except DatabaseError as e:
        raise SystemExit(str(e))
    except OperationFailure as e:
        # the code name (like AuthenticationFailed) says what went wrong without
        # printing anything from the connection string
        name = (e.details or {}).get("codeName", "")
        hint = " - check the username and password" if e.code == 18 else ""
        raise SystemExit("MongoDB error: %s %s%s" % (e.code, name, hint))
    except PyMongoError as e:
        raise SystemExit("MongoDB error: %s" % type(e).__name__)


if __name__ == "__main__":
    main()
