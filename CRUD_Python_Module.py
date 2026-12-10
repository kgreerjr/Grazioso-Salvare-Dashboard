# Example Python Code to Insert a Document
from pymongo import MongoClient
from bson.objectid import ObjectId
from pymongo.errors import PyMongoError


class AnimalShelter(object):
    """ CRUD operations for Animal collection in MongoDB """

    # updated to take the username and password as arguments so the credentials
    # get passed in when the class is instantiated instead of being hard-coded
    def __init__(self, username, password):
        # Initializing the MongoClient. This helps to access the MongoDB
        # databases and collections. This is hard-wired to use the aac
        # database, the animals collection, and the aac user.
        #
        # Connection Variables
        #
        USER = username
        PASS = password
        HOST = 'localhost'
        PORT = 27017
        DB = 'aac'
        COL = 'animals'
        #
        # Initialize Connection
        #
        try:
            self.client = MongoClient('mongodb://%s:%s@%s:%d' % (USER, PASS, HOST, PORT))
            self.database = self.client['%s' % (DB)]
            self.collection = self.database['%s' % (COL)]

        # stop here if the connection or authentication fails instead of failing later
        except PyMongoError as e:
            raise Exception("Connection to MongoDB failed: %s" % (e))

    # Create a method to return the next available record number for use in the create method

    # Complete this create method to implement the C in CRUD.
    # takes a dictionary of key/value pairs, returns True on success and False otherwise
    def create(self, data):

        # nothing to insert if the caller passed an empty dictionary or None
        if data is None or not isinstance(data, dict) or len(data) == 0:
            print("Nothing to save, because data parameter is empty")
            return False

        try:
            result = self.collection.insert_one(data)  # data should be dictionary

            # acknowledged comes back True when the server confirms the write
            return result.acknowledged

        # catch any driver error so a bad insert doesn't crash the calling script
        except PyMongoError as e:
            print("Insert failed: %s" % (e))
            return False

    # Create method to implement the R in CRUD.
    # takes a dictionary of key/value pairs, returns a list of results or an empty list
    def read(self, query):

        # a query has to be a dictionary, an empty one {} is allowed and returns everything
        if query is None or not isinstance(query, dict):
            print("Nothing to search, because query parameter is empty")
            return []

        try:
            # find() hands back a cursor, so loop through it to build the list
            cursor = self.collection.find(query)
            results = [document for document in cursor]
            return results

        # return an empty list on failure so the caller always gets a list back
        except PyMongoError as e:
            print("Query failed: %s" % (e))
            return []

    # Create method to implement the U in CRUD.
    # takes a query dictionary and an update dictionary, returns how many documents changed
    def update(self, query, update_data):

        # both parameters have to be dictionaries or there is nothing to match and nothing to set
        if query is None or not isinstance(query, dict):
            print("Nothing to update, because query parameter is empty")
            return 0

        if update_data is None or not isinstance(update_data, dict) or len(update_data) == 0:
            print("Nothing to update, because update parameter is empty")
            return 0

        try:
            # update_many so every document that matches gets changed, not just the first one
            # $set is added here if the caller did not already pass an update operator
            if not any(key.startswith("$") for key in update_data):
                update_data = {"$set": update_data}

            result = self.collection.update_many(query, update_data)

            # modified_count is the number the rubric asks for, not matched_count
            return result.modified_count

        # return 0 on failure so the caller still gets a number back instead of an error
        except PyMongoError as e:
            print("Update failed: %s" % (e))
            return 0

    # Create method to implement the D in CRUD.
    # takes a dictionary of key/value pairs, returns how many documents were removed
    def delete(self, query):

        # an empty query would wipe the whole collection, so require a real dictionary with something in it
        if query is None or not isinstance(query, dict) or len(query) == 0:
            print("Nothing to delete, because query parameter is empty")
            return 0

        try:
            # delete_many so a query matching several documents removes all of them
            result = self.collection.delete_many(query)

            # deleted_count is the number of documents that were actually taken out
            return result.deleted_count

        # return 0 on failure so the calling script does not crash on a bad delete
        except PyMongoError as e:
            print("Delete failed: %s" % (e))
            return 0