# ============================================================================
# Name        : records.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Everything about the shape of one animal record - the
#               breed_tags field the migration adds, the $jsonSchema validator
#               MongoDB enforces on the collection, and the same rules checked
#               in Python so staff get a clear message before a bad record ever
#               reaches the database. The schema is the last line of defense,
#               the Python check is there for a friendly error
# ============================================================================

import math
import re
from datetime import datetime, timedelta

# the values that exist in the shelter data, anything else is rejected
ANIMAL_TYPES = ["Dog", "Cat", "Other", "Bird", "Livestock"]
SEXES = ["Intact Female", "Intact Male", "Spayed Female", "Neutered Male", "Unknown"]
OUTCOME_TYPES = ["Adoption", "Transfer", "Return to Owner", "Euthanasia", "Died",
                 "Disposal", "Rto-Adopt", "Missing", "Relocate"]

ANIMAL_ID_PATTERN = r"^A[0-9]{6}$"

# letters, numbers, spaces and the few marks real names and breeds use, so no
# control characters, angle brackets or $ can get into a record
TEXT_PATTERN = r"^[A-Za-z0-9 ,.'()&/*+-]*$"

MAX_BREED = 100
MAX_NAME = 50
MAX_COLOR = 50
MAX_AGE_WEEKS = 1560  # 30 years

# austin area box, a pin outside it is almost always a typo
LAT_RANGE = (29.5, 31.5)
LONG_RANGE = (-98.5, -96.5)


def breed_tags(breed):
    # split a breed string into the separate breeds in it so the rescue filters
    # can match them with an index instead of an unanchored $regex
    # "German Shepherd/Labrador Retriever" -> ["German Shepherd", "Labrador Retriever"]
    # "Labrador Retriever Mix" -> ["Labrador Retriever Mix", "Labrador Retriever"]
    # the Mix version is kept as its own tag because the spec lists
    # "Labrador Retriever Mix" by name, so the water filter keeps returning the
    # exact same dogs it did in version 1.0
    tags = []
    if not isinstance(breed, str):
        return tags
    for part in breed.split("/"):
        part = part.strip()
        if part and part not in tags:
            tags.append(part)
        if part.endswith(" Mix"):
            base = part[:-4].strip()
            if base and base not in tags:
                tags.append(base)
    return tags


# MongoDB validator for the animals collection
# validationLevel is moderate in manage.py, so the one existing record with a
# negative age (A749253, -7 weeks) isn't blocked, but every new record and every
# record that is already valid has to follow these rules
ANIMAL_SCHEMA = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["rec_num", "animal_id", "animal_type", "breed", "breed_tags",
                     "sex_upon_outcome", "age_upon_outcome_in_weeks",
                     "outcome_type", "location_lat", "location_long"],
        "properties": {
            "rec_num": {"bsonType": ["int", "long"], "minimum": 0},
            "animal_id": {"bsonType": "string", "pattern": ANIMAL_ID_PATTERN},
            "animal_type": {"enum": ANIMAL_TYPES},
            "breed": {"bsonType": "string", "minLength": 1, "maxLength": MAX_BREED},
            "breed_tags": {"bsonType": "array", "minItems": 1, "maxItems": 10,
                           "items": {"bsonType": "string", "maxLength": MAX_BREED}},
            "name": {"bsonType": "string", "maxLength": MAX_NAME},
            "color": {"bsonType": "string", "maxLength": MAX_COLOR},
            "sex_upon_outcome": {"enum": SEXES},
            "age_upon_outcome_in_weeks": {"bsonType": "number", "minimum": 0,
                                          "maximum": MAX_AGE_WEEKS},
            # two existing records have a blank outcome, so blank is allowed here
            # but the staff form only offers real outcomes
            "outcome_type": {"enum": OUTCOME_TYPES + [""]},
            "location_lat": {"bsonType": "number", "minimum": -90, "maximum": 90},
            "location_long": {"bsonType": "number", "minimum": -180, "maximum": 180},
        },
    }
}


def _clean_text(value, field, max_len, required, errors):
    if value is None:
        value = ""
    if not isinstance(value, str):
        errors.append("%s must be text" % field)
        return ""
    value = value.strip()
    if required and not value:
        errors.append("%s is required" % field)
    elif len(value) > max_len:
        errors.append("%s must be %d characters or fewer" % (field, max_len))
    elif not re.match(TEXT_PATTERN, value):
        errors.append("%s has characters that aren't allowed" % field)
    return value


def _clean_number(value, field, low, high, errors):
    try:
        number = float(value)
    except (TypeError, ValueError):
        errors.append("%s must be a number" % field)
        return None
    # nan and inf pass float() but aren't real values
    if math.isnan(number) or math.isinf(number) or not (low <= number <= high):
        errors.append("%s must be between %s and %s" % (field, low, high))
        return None
    return number


def _age_text(weeks):
    # same style as the shelter data, "3 years", "7 months", "2 weeks"
    if weeks >= 52:
        years = int(weeks // 52)
        return "%d year%s" % (years, "" if years == 1 else "s")
    if weeks >= 4.35:
        months = int(weeks // 4.35)
        return "%d month%s" % (months, "" if months == 1 else "s")
    return "%d weeks" % int(weeks)


def build_new_record(form, rec_num, now=None):
    # check every field a staff member typed in and build the full record
    # returns (record, []) when it's good or (None, [errors]) when it isn't
    errors = []
    form = form or {}

    animal_id = (form.get("animal_id") or "").strip().upper()
    if not re.match(ANIMAL_ID_PATTERN, animal_id):
        errors.append("Animal ID must be the letter A and 6 digits, like A123456")

    animal_type = form.get("animal_type")
    if animal_type not in ANIMAL_TYPES:
        errors.append("Pick an animal type from the list")

    sex = form.get("sex_upon_outcome")
    if sex not in SEXES:
        errors.append("Pick a sex from the list")

    outcome = form.get("outcome_type")
    if outcome not in OUTCOME_TYPES:
        errors.append("Pick an outcome from the list")

    breed = _clean_text(form.get("breed"), "Breed", MAX_BREED, True, errors)
    name = _clean_text(form.get("name"), "Name", MAX_NAME, False, errors)
    color = _clean_text(form.get("color"), "Color", MAX_COLOR, False, errors)
    weeks = _clean_number(form.get("age_upon_outcome_in_weeks"), "Age in weeks",
                          0, MAX_AGE_WEEKS, errors)
    lat = _clean_number(form.get("location_lat"), "Latitude", *LAT_RANGE, errors=errors)
    lon = _clean_number(form.get("location_long"), "Longitude", *LONG_RANGE, errors=errors)

    if errors:
        return None, errors

    now = now or datetime.now()
    born = now - timedelta(weeks=weeks)
    record = {
        "rec_num": int(rec_num),
        "age_upon_outcome": _age_text(weeks),
        "animal_id": animal_id,
        "animal_type": animal_type,
        "breed": breed,
        "breed_tags": breed_tags(breed),
        "color": color,
        "date_of_birth": born.strftime("%Y-%m-%d"),
        "datetime": now.strftime("%Y-%m-%d %H:%M:%S"),
        "monthyear": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "name": name,
        "outcome_subtype": "",
        "outcome_type": outcome,
        "sex_upon_outcome": sex,
        "location_lat": lat,
        "location_long": lon,
        "age_upon_outcome_in_weeks": weeks,
    }
    return record, []


def record_from_csv_row(row, with_tags=True):
    # one row of aac_shelter_outcomes.csv to a document, the numbers are stored
    # as numbers so the age range filter and the map work without converting
    # with_tags=False gives the record the way version 1.0 stored it
    record = {
        # the first column has no header in the csv, it's the record number
        "rec_num": int(row[""]),
        "age_upon_outcome": row["age_upon_outcome"],
        "animal_id": row["animal_id"],
        "animal_type": row["animal_type"],
        "breed": row["breed"],
        "color": row["color"],
        "date_of_birth": row["date_of_birth"],
        "datetime": row["datetime"],
        "monthyear": row["monthyear"],
        "name": row["name"],
        "outcome_subtype": row["outcome_subtype"],
        "outcome_type": row["outcome_type"],
        "sex_upon_outcome": row["sex_upon_outcome"],
        "location_lat": float(row["location_lat"]),
        "location_long": float(row["location_long"]),
        "age_upon_outcome_in_weeks": float(row["age_upon_outcome_in_weeks"]),
    }
    if with_tags:
        record["breed_tags"] = breed_tags(record["breed"])
    return record
