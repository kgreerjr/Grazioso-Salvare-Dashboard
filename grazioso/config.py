# ============================================================================
# Name        : config.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Reads every setting from environment variables (or a .env file
#               that stays out of git). Version 1.0 had the database username
#               and password typed right into the notebook, so anyone who saw
#               the code had the login. Now the code has no secrets in it at all
#               and the app refuses to start if a required one is missing,
#               instead of falling back to a default password
# ============================================================================

import os
from dataclasses import dataclass
from urllib.parse import quote_plus

try:
    # .env is optional, real environment variables always win over it
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass


# raised when a required setting is missing or can't be used
class ConfigError(Exception):
    pass


def _required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError("%s is not set, copy .env.example to .env and fill it in" % name)
    return value


def _flag(name, default):
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def build_mongo_uri(user, password, host, port, auth_db):
    # quote_plus so a password with @, : or / in it can't break the URI apart,
    # version 1.0 dropped the raw password straight into the string
    return "mongodb://%s:%s@%s:%d/?authSource=%s" % (
        quote_plus(user), quote_plus(password), host, port, quote_plus(auth_db))


@dataclass(frozen=True)
class Settings:
    mongo_uri: str
    db_name: str
    collection: str
    secret_key: str
    cookie_secure: bool
    session_minutes: int
    host: str
    port: int
    debug: bool

    # never print the URI or secret key if a Settings object ends up in a log
    def __repr__(self):
        return "Settings(db=%s, collection=%s, host=%s, port=%d, debug=%s)" % (
            self.db_name, self.collection, self.host, self.port, self.debug)


def load_settings():
    db_name = os.environ.get("GS_DB_NAME", "aac").strip() or "aac"

    # a full URI is for MongoDB Atlas (mongodb+srv://...), otherwise build one
    # from the parts so the password gets escaped
    uri = os.environ.get("GS_MONGO_URI", "").strip()
    if not uri:
        uri = build_mongo_uri(
            _required("GS_MONGO_USER"),
            _required("GS_MONGO_PASSWORD"),
            os.environ.get("GS_MONGO_HOST", "localhost").strip() or "localhost",
            int(os.environ.get("GS_MONGO_PORT", "27017")),
            os.environ.get("GS_MONGO_AUTH_DB", db_name).strip() or db_name,
        )

    # the session cookie is signed with this key, a short one can be guessed
    secret_key = _required("GS_SECRET_KEY")
    if len(secret_key) < 32:
        raise ConfigError("GS_SECRET_KEY must be at least 32 characters")

    return Settings(
        mongo_uri=uri,
        db_name=db_name,
        collection=os.environ.get("GS_COLLECTION", "animals").strip() or "animals",
        secret_key=secret_key,
        # on by default, only turn it off for a browser that won't send secure
        # cookies to http://localhost (Safari)
        cookie_secure=_flag("GS_COOKIE_SECURE", True),
        session_minutes=int(os.environ.get("GS_SESSION_MINUTES", "30")),
        # 127.0.0.1 so the dashboard isn't reachable from the rest of the network
        # unless someone chooses that on purpose
        host=os.environ.get("GS_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(os.environ.get("GS_PORT", "8050")),
        # version 1.0 always ran with debug=True, which shows stack traces to the user
        debug=_flag("GS_DEBUG", False),
    )
