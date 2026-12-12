# ============================================================================
# Name        : animal_shelter.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : CRUD module for the animals collection, rebuilt from
#               CRUD_Python_Module.py in CS 340. Version 1.0 had the host, port,
#               database and collection hard-wired, never found out about a bad
#               password until the first query (MongoClient connects lazily, so
#               the try/except around it never caught anything), and returned an
#               empty list on any error, which is what made the notebook crash on
#               df.drop('_id') with no real explanation. Version 2.0 takes its
#               connection from config, checks it on startup with a ping, raises
#               DatabaseError instead of hiding failures, and adds projections,
#               paging, counting, aggregation and an atomic record number
# ============================================================================

import logging
from datetime import datetime, timezone

from pymongo import MongoClient, ReturnDocument
from pymongo.errors import PyMongoError

log = logging.getLogger(__name__)

# hard cap on one page of results, so no caller can pull the whole collection
# into memory the way read({}) did at startup in version 1.0
MAX_PAGE = 100


# raised when the database can't be reached or rejects an operation,
# the dashboard catches it and shows a message instead of an empty table
class DatabaseError(Exception):
    pass


class AnimalShelter(object):
    """ CRUD operations for Animal collection in MongoDB """

    # updated to take a connection string from config instead of a username and
    # password, and to accept an existing client so the tests can pass in mongomock
    def __init__(self, uri=None, db_name="aac", collection="animals", client=None,
                 timeout_ms=5000):
        if client is None and not uri:
            raise ValueError("a MongoDB URI or client is required")
        try:
            self.client = client or MongoClient(uri, serverSelectionTimeoutMS=timeout_ms,
                                                appname="grazioso-dashboard")
            # ping right away so a wrong password or a stopped server fails here
            # with a clear message, not three callbacks later
            self.client.admin.command("ping")
        except PyMongoError as e:
            # log the error type only, the full message can include the host
            log.error("MongoDB connection failed: %s", type(e).__name__)
            raise DatabaseError("Could not connect to MongoDB, check the server and "
                                "the credentials in .env") from e

        self.database = self.client[db_name]
        self.collection = self.database[collection]
        self.counters = self.database["counters"]

    # returns the next record number by bumping a counter document atomically,
    # two staff members saving at the same time can't get the same number
    # (version 1.0 only had a comment saying this method should exist)
    def next_record_number(self):
        try:
            counter = self.counters.find_one_and_update(
                {"_id": "rec_num"}, {"$inc": {"value": 1}},
                upsert=True, return_document=ReturnDocument.AFTER)
            return int(counter["value"])
        except PyMongoError as e:
            log.error("next_record_number failed: %s", type(e).__name__)
            raise DatabaseError("Could not get a record number") from e

    # writes who changed what to audit_log, the app's database user can only
    # insert there, so the app itself can't edit or erase its own history
    def audit(self, username, action, rec_num):
        try:
            self.database["audit_log"].insert_one({
                "username": username, "action": action, "rec_num": int(rec_num),
                "at": datetime.now(timezone.utc)})
        except PyMongoError as e:
            log.error("Audit write failed: %s", type(e).__name__)
            raise DatabaseError("The change could not be logged") from e

    # C in CRUD
    # takes a dictionary of key/value pairs, returns True on success
    def create(self, data):

        # nothing to insert if the caller passed an empty dictionary or None
        if data is None or not isinstance(data, dict) or len(data) == 0:
            raise ValueError("Nothing to save, because data parameter is empty")

        try:
            result = self.collection.insert_one(data)  # data should be dictionary

            # acknowledged comes back True when the server confirms the write
            return result.acknowledged

        # the $jsonSchema validator rejects a bad record here too
        except PyMongoError as e:
            log.error("Insert failed: %s", type(e).__name__)
            raise DatabaseError("The record could not be saved") from e

    # R in CRUD
    # projection limits the fields sent back, skip and limit do the paging on the
    # server, and sort is a list of (field, direction) pairs
    def read(self, query, projection=None, skip=0, limit=MAX_PAGE, sort=None):

        # a query has to be a dictionary, an empty one {} is allowed
        if query is None or not isinstance(query, dict):
            raise ValueError("query must be a dictionary")

        # clamp paging so a bad page number can't turn into a full collection read
        skip = max(0, int(skip))
        limit = min(max(1, int(limit)), MAX_PAGE)

        try:
            cursor = self.collection.find(query, projection).skip(skip).limit(limit)
            if sort:
                cursor = cursor.sort(sort)
            return list(cursor)
        except PyMongoError as e:
            log.error("Query failed: %s", type(e).__name__)
            raise DatabaseError("The search could not be run") from e

    # count the matching records so the table knows how many pages there are,
    # without sending any of them back
    def count(self, query):
        if query is None or not isinstance(query, dict):
            raise ValueError("query must be a dictionary")
        try:
            return self.collection.count_documents(query)
        except PyMongoError as e:
            log.error("Count failed: %s", type(e).__name__)
            raise DatabaseError("The search could not be run") from e

    # runs an aggregation pipeline, used for the breed pie chart so MongoDB does
    # the grouping instead of pandas
    def aggregate(self, pipeline):
        if not isinstance(pipeline, list) or len(pipeline) == 0:
            raise ValueError("pipeline must be a non-empty list")
        try:
            return list(self.collection.aggregate(pipeline))
        except PyMongoError as e:
            log.error("Aggregate failed: %s", type(e).__name__)
            raise DatabaseError("The chart data could not be loaded") from e

    # U in CRUD
    # takes a query dictionary and an update dictionary, returns how many documents changed
    def update(self, query, update_data):

        # an empty query would update every animal in the collection, version 1.0
        # allowed that, so now a real query is required just like delete
        if query is None or not isinstance(query, dict) or len(query) == 0:
            raise ValueError("Nothing to update, because query parameter is empty")

        if update_data is None or not isinstance(update_data, dict) or len(update_data) == 0:
            raise ValueError("Nothing to update, because update parameter is empty")

        # $set is added here if the caller did not already pass an update operator
        if not any(key.startswith("$") for key in update_data):
            update_data = {"$set": update_data}

        try:
            result = self.collection.update_many(query, update_data)

            # modified_count, not matched_count
            return result.modified_count

        except PyMongoError as e:
            log.error("Update failed: %s", type(e).__name__)
            raise DatabaseError("The record could not be updated") from e

    # D in CRUD
    # kept for the module's API, but the dashboard's database user has no remove
    # privilege, so MongoDB itself refuses this when the app calls it
    def delete(self, query):

        # an empty query would wipe the whole collection, so require a real dictionary with something in it
        if query is None or not isinstance(query, dict) or len(query) == 0:
            raise ValueError("Nothing to delete, because query parameter is empty")

        try:
            result = self.collection.delete_many(query)
            return result.deleted_count
        except PyMongoError as e:
            log.error("Delete failed: %s", type(e).__name__)
            raise DatabaseError("The record could not be deleted") from e
