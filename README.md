# Grazioso-Salvare-Dashboard

A Python dashboard that searches a MongoDB database of 10,000 Austin Animal Center records for dogs that fit Grazioso Salvare's water, mountain, and disaster rescue training.

Version 2.0 is my CS 499 Enhancement Three (Databases). Version 1.0, the notebook and CRUD module as I submitted them for CS 340, is tagged [`v1.0-original`](../../tree/v1.0-original), and the full set of changes is in [pull request #1](../../pull/1).

## About

- Moved the dashboard out of a Jupyter notebook into a standalone Dash and Flask app with server-side paging, sorting, and filtering, and replaced pandas breed counts with a `$match` / `$group` aggregation pipeline.
- Migrated every record to an indexed `breed_tags` field with a compound index, taking the water rescue query from 10,000 documents examined to 17 (4.29 ms to 0.20 ms median, measured with `explain()`).
- Secured the stack with credentials in environment variables, a least-privilege MongoDB role, bcrypt logins with viewer and staff roles, allow-listed filters against NoSQL injection, a `$jsonSchema` validator, and an insert-only audit log.
- Backed it with 127 pytest tests and a `manage.py verify` command that runs 10 security checks against the real database.

## What changed

| Version 1.0 | Version 2.0 | Why |
|---|---|---|
| Ran only inside JupyterLab with `jupyter_dash` | Standalone Dash app (`app.py`) on Flask | `jupyter_dash` is deprecated, and a notebook isn't something a client can run |
| `read({})` loaded all 10,000 records into pandas at startup | Projection + server-side paging, sorting and filtering (`page_action="custom"`) | Only one page of 10 rows ever leaves the database |
| Breed counts done with pandas `value_counts()` | `$match` / `$group` / `$sort` / `$limit` pipeline | MongoDB does the grouping |
| Breed matched with an unanchored `$regex` | Indexed `breed_tags` array matched with `$in`, plus a compound index | Without a `^` prefix, MongoDB can't turn a regex into an index range, so every breed gets checked. The migration checks the new query returns the exact same dogs |
| No indexes | `rescue_filter` compound index (equality, then multikey, then range), unique `rec_num` | See `manage.py explain` |
| No schema | `$jsonSchema` validator | Bad records are rejected by the database itself |
| Username and password typed into the notebook | Environment variables / `.env`, password escaped with `quote_plus` | No secrets in the code |
| App connected as a general-purpose user | `aac_app` user with a custom role: find, insert and update on three collections, insert only on the audit log | It can't delete, drop or create indexes, even if the app is compromised |
| No login | Sign in page, bcrypt (cost 12), viewer and staff roles, 5 try / 5 minute lockout, CSRF tokens, HttpOnly SameSite cookie | Same password rules as my CS 360 enhancement (15 to 64 characters, NIST SP 800-63B-4) |
| No input checks | Rescue type, filter columns, operators and sort columns are allow-listed, text is `re.escape`d | Stops NoSQL injection like `{"$where": ...}` |
| Map read columns by position (`iloc[row, 13]`) | Fields read by name | Works no matter the column order |
| Errors returned `[]`, so a bad password showed up as a `KeyError` on `_id` | Connection checked with `ping` on startup, `DatabaseError` raised and shown as a message | Clear failures |
| `debug=True` | Debug off by default, bound to 127.0.0.1 | No stack traces shown to users |
| No tests | 127 pytest tests (mongomock) + `manage.py verify` against real MongoDB | |

New for staff: add a record (with an atomic record number from a `counters` collection) and change the outcome of the selected row. Every change is written to `audit_log`, where the app user can only insert.

## Run it on macOS (local MongoDB)

1. Install MongoDB and start it:

   ```
   brew tap mongodb/brew
   brew install mongodb-community
   brew services start mongodb-community
   ```

2. Create an admin user (only `manage.py` uses it, the app never does):

   ```
   mongosh
   use admin
   db.createUser({user: "siteAdmin", pwd: passwordPrompt(), roles: [
     {role: "userAdminAnyDatabase", db: "admin"},
     {role: "dbAdminAnyDatabase", db: "admin"},
     {role: "readWriteAnyDatabase", db: "admin"}]})
   exit
   ```

3. Turn on authorization. Out of the box, a local MongoDB lets anyone on the machine read and delete everything. Add this to `/opt/homebrew/etc/mongod.conf`, then restart:

   ```
   security:
     authorization: enabled
   ```

   ```
   brew services restart mongodb-community
   ```

4. Set up Python (3.10 or newer):

   ```
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-dev.txt
   cp .env.example .env
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into GS_SECRET_KEY
   ```

5. Put a password for the `aac_app` database user in `.env` as `GS_MONGO_PASSWORD` (20+ characters), then set up the database. Setup creates `aac_app` with that same password. The admin password is read once into the terminal session and never saved:

   ```
   read -rs "GS_ADMIN_PASSWORD?siteAdmin password: " && echo
   export GS_ADMIN_USER=siteAdmin GS_ADMIN_PASSWORD
   python manage.py setup
   ```

6. Make dashboard logins, check the security settings, and compare the queries:

   ```
   python manage.py add-user --username kenny --role staff
   python manage.py add-user --username trainer --role viewer
   python manage.py verify
   python manage.py explain
   unset GS_ADMIN_PASSWORD
   ```

7. Run the dashboard and open http://127.0.0.1:8050

   ```
   python app.py
   ```

## MongoDB Atlas instead

Put the full connection string in `GS_MONGO_URI`. Atlas doesn't allow creating roles from a script, so make a database user in the Atlas UI with a custom role that has only `find`, `insert` and `update` on `aac.animals`, `aac.app_users` and `aac.counters`, and only `insert` on `aac.audit_log`. Import the data and run the migration, validator and indexes with an Atlas admin user.

## Schema validation and existing data

`manage.py setup` turns on a `$jsonSchema` validator (`grazioso/records.py`) with `validationLevel: "moderate"` and `validationAction: "error"`. MongoDB's moderate level means:

- **New records** always have to pass, so a record with an unknown animal type or a negative age is rejected by the database itself (the dashboard checks the same rules first and shows a message).
- **Updates to records that already pass** have to keep passing.
- **Updates to records that already fail** are not checked. The one record in the shelter data that fails is A749253, with an age of -7 weeks. Staff can still record an outcome for it, and the bad age stays until someone corrects it at the source.

I chose moderate over strict on purpose. Strict would block every update to A749253 until the age was fixed, and fixing it myself would mean making up an age. Setup counts and lists every record that fails the rules each time it runs (see `results/setup.txt`), so the bad record is never hidden.

## Tests

```
python -m pytest
```

mongomock stands in for MongoDB, so the tests need no server. The parts mongomock can't check (users and roles, the validator, `explain`) are what `manage.py verify` and `manage.py explain` check against real MongoDB.

## Files

```
app.py                  starts the dashboard
manage.py               setup, add-user, verify, explain
grazioso/config.py      settings from environment variables
grazioso/records.py     breed_tags, $jsonSchema validator, new record checks
grazioso/queries.py     rescue queries, table filter parser, sort allow-list, pie pipeline
grazioso/animal_shelter.py  CRUD module (version 2.0 of CRUD_Python_Module.py)
grazioso/auth.py        bcrypt logins, roles, lockout
grazioso/web.py         Flask sign in / sign out, request guard, security headers
grazioso/dashboard.py   Dash layout and callbacks
tests/                  pytest tests
data/                   aac_shelter_outcomes.csv (10,000 Austin Animal Center records)
results/                output from my MacBook run (MongoDB 9.0.8): setup_first_run.txt (import +
                        migration), setup.txt (rerun), verify.txt (10 of 10), explain_results.md
```

## Built With

Python | Dash | Flask | Plotly | Dash Leaflet | PyMongo | MongoDB | bcrypt | pytest | mongomock

## Course

CS 340 - Client/Server Development | Southern New Hampshire University
