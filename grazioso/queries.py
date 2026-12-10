# ============================================================================
# Name        : queries.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Builds every MongoDB query the dashboard runs. Nothing a user
#               types is ever used as a query key or operator - the rescue type
#               has to be one of four allowed names, table filters can only name
#               allowed columns and operators, and text is escaped before it goes
#               into a $regex. This is what keeps someone from sending something
#               like {"$where": ...} or {"$ne": null} through the dashboard
# ============================================================================

import copy
import math
import re

# rescue type and preferred dog breeds table from the dashboard specifications
# document - version 1.0 matched breed with an unanchored $regex, and without a
# ^ prefix MongoDB can't turn a regex into an index range, so every breed value
# has to be checked one by one. These now match the indexed breed_tags field with $in
# (the migration in manage.py checks both ways return the same dogs)
RESCUE_TYPES = {
    # water rescue - intact females between 26 and 156 weeks old
    "water": {
        "breeds": ["Labrador Retriever Mix", "Chesapeake Bay Retriever", "Newfoundland"],
        "sex": "Intact Female", "min_weeks": 26.0, "max_weeks": 156.0,
    },
    # mountain or wilderness rescue - intact males between 26 and 156 weeks old
    "mountain": {
        "breeds": ["German Shepherd", "Alaskan Malamute", "Old English Sheepdog",
                   "Siberian Husky", "Rottweiler"],
        "sex": "Intact Male", "min_weeks": 26.0, "max_weeks": 156.0,
    },
    # disaster or individual tracking - intact males between 20 and 300 weeks old
    "disaster": {
        "breeds": ["Doberman Pinscher", "German Shepherd", "Golden Retriever",
                   "Bloodhound", "Rottweiler"],
        "sex": "Intact Male", "min_weeks": 20.0, "max_weeks": 300.0,
    },
}

ALLOWED_FILTERS = ["water", "mountain", "disaster", "reset"]

# columns shown in the table, in the same order as version 1.0, the projection
# leaves out _id (the ObjectId that crashed the data table) and breed_tags
TABLE_FIELDS = ["rec_num", "age_upon_outcome", "animal_id", "animal_type", "breed",
                "color", "date_of_birth", "datetime", "monthyear", "name",
                "outcome_subtype", "outcome_type", "sex_upon_outcome",
                "location_lat", "location_long", "age_upon_outcome_in_weeks"]
TABLE_PROJECTION = dict({"_id": 0}, **{field: 1 for field in TABLE_FIELDS})

NUMERIC_FIELDS = {"rec_num", "location_lat", "location_long", "age_upon_outcome_in_weeks"}
TEXT_FIELDS = set(TABLE_FIELDS) - NUMERIC_FIELDS

# limits on the filter row so it can't be used to send a huge query
MAX_FILTER_LENGTH = 500
MAX_FILTER_PARTS = 8
MAX_VALUE_LENGTH = 60

# operators the dash table filter row sends, mapped to what we allow - dash puts
# an i (case-insensitive) or s (case-sensitive) in front of every operator, like
# "icontains" or "i>", so that letter is taken off before checking
_TEXT_OPS = {"contains", "=", "eq", "!=", "ne"}
_NUMBER_OPS = {"=": "$eq", "eq": "$eq", "!=": "$ne", "ne": "$ne", ">": "$gt", "gt": "$gt",
               ">=": "$gte", "ge": "$gte", "<": "$lt", "lt": "$lt", "<=": "$lte", "le": "$lte"}

_PART = re.compile(r"^\{(?P<col>[a-z_]+)\}\s+(?P<op>[a-z!=<>]+)\s+(?P<val>.+)$")


def rescue_query(filter_type):
    # returns the query for one rescue type, or {} for reset
    # anything outside the allowed list is refused instead of guessed at
    if filter_type not in ALLOWED_FILTERS:
        raise ValueError("That filter is not available")
    if filter_type == "reset":
        return {}
    rescue = RESCUE_TYPES[filter_type]
    # deepcopy so a caller changing the query can't change the table above
    return copy.deepcopy({
        "animal_type": "Dog",
        "sex_upon_outcome": rescue["sex"],
        "breed_tags": {"$in": rescue["breeds"]},
        "age_upon_outcome_in_weeks": {"$gte": rescue["min_weeks"], "$lte": rescue["max_weeks"]},
    })


def legacy_rescue_query(filter_type):
    # the exact version 1.0 query, kept only so manage.py explain can compare
    # it against the new one, the dashboard never runs this
    rescue = RESCUE_TYPES[filter_type]
    return {
        "animal_type": "Dog",
        "breed": {"$regex": "|".join(rescue["breeds"])},
        "sex_upon_outcome": rescue["sex"],
        "age_upon_outcome_in_weeks": {"$gte": rescue["min_weeks"], "$lte": rescue["max_weeks"]},
    }


def _strip_quotes(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'`":
        value = value[1:-1]
    return value


def parse_table_filter(filter_query):
    # turns the dash table filter row, like {breed} contains "Lab" && {age_upon_outcome_in_weeks} > 50,
    # into a MongoDB query - raises ValueError for anything it doesn't understand
    if not filter_query:
        return {}
    if not isinstance(filter_query, str) or len(filter_query) > MAX_FILTER_LENGTH:
        raise ValueError("That filter is too long")

    parts = [p.strip() for p in filter_query.split(" && ") if p.strip()]
    if len(parts) > MAX_FILTER_PARTS:
        raise ValueError("Too many filters at once")

    conditions = []
    for part in parts:
        match = _PART.match(part)
        if not match:
            raise ValueError("That filter could not be read")

        column, op = match.group("col"), match.group("op")
        if op[:1] in ("i", "s") and (op[1:] in _TEXT_OPS or op[1:] in _NUMBER_OPS):
            op = op[1:]
        value = _strip_quotes(match.group("val"))

        # only columns that are actually in the table
        if column not in TEXT_FIELDS and column not in NUMERIC_FIELDS:
            raise ValueError("That column can't be filtered")
        if len(value) == 0 or len(value) > MAX_VALUE_LENGTH:
            raise ValueError("Filter text must be 1 to %d characters" % MAX_VALUE_LENGTH)

        if column in NUMERIC_FIELDS:
            if op not in _NUMBER_OPS:
                raise ValueError("Use =, !=, >, >=, < or <= on number columns")
            try:
                number = float(value)
            except ValueError:
                raise ValueError("That column needs a number") from None
            if math.isnan(number) or math.isinf(number):
                raise ValueError("That column needs a number")
            conditions.append({column: {_NUMBER_OPS[op]: number}})
            continue

        if op not in _TEXT_OPS:
            raise ValueError("Use contains, = or != on text columns")

        # re.escape turns whatever was typed into plain text, so a filter like
        # (a+)+$ can't become a slow regex and .* can't match everything
        escaped = re.escape(value)
        if op == "contains":
            conditions.append({column: {"$regex": escaped, "$options": "i"}})
        elif op in ("=", "eq"):
            conditions.append({column: {"$regex": "^%s$" % escaped, "$options": "i"}})
        else:
            conditions.append({column: {"$not": re.compile("^%s$" % escaped, re.IGNORECASE)}})

    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


def combine(*queries):
    # joins the rescue query and the table filter with $and, skipping empty ones
    queries = [q for q in queries if q]
    if not queries:
        return {}
    if len(queries) == 1:
        return queries[0]
    return {"$and": queries}


def table_sort(sort_by):
    # dash sends sort_by as [{"column_id": ..., "direction": "asc"}], only table
    # columns are allowed, and rec_num is always last so paging is stable
    sort = []
    for item in (sort_by or [])[:3]:
        column = item.get("column_id") if isinstance(item, dict) else None
        if column in TABLE_FIELDS and column != "rec_num":
            sort.append((column, -1 if item.get("direction") == "desc" else 1))
    sort.append(("rec_num", 1))
    return sort


def breed_pie_pipeline(match):
    # counts the top ten breeds inside MongoDB, version 1.0 did this with
    # value_counts() in pandas after loading every record
    return [
        {"$match": match},
        {"$group": {"_id": "$breed", "count": {"$sum": 1}}},
        {"$sort": {"count": -1, "_id": 1}},
        {"$limit": 10},
    ]
