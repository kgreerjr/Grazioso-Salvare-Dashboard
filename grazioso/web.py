# ============================================================================
# Name        : web.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : The Flask server the dashboard runs on. It adds the sign in and
#               sign out pages and checks every request before Dash sees it, so
#               the page, the Dash callbacks, and the JavaScript bundles all need a
#               signed in session. Version 1.0 had no login at all, anyone who
#               could reach port 8050 could see every record. The login form has a
#               CSRF token, the session cookie is HttpOnly and SameSite, and every
#               response gets basic security headers
# ============================================================================

import hmac
import logging
import secrets
from datetime import timedelta

from flask import Flask, jsonify, redirect, render_template_string, request, session

log = logging.getLogger(__name__)

# the only paths a signed out visitor can reach
PUBLIC_PATHS = {"/login"}

LOGIN_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Sign in - Grazioso Salvare Dashboard</title>
  <style>
    body { font-family: Arial, sans-serif; background: #f4f4f4; margin: 0; }
    main { max-width: 360px; margin: 80px auto; background: #fff; padding: 32px;
           border: 1px solid #ddd; border-radius: 6px; }
    h1 { font-size: 22px; margin-top: 0; }
    label { display: block; margin-top: 16px; font-weight: bold; }
    input { width: 100%; box-sizing: border-box; padding: 8px; margin-top: 4px; font-size: 15px; }
    button { margin-top: 20px; width: 100%; padding: 10px; font-size: 15px;
             background: #1f4e79; color: #fff; border: 0; border-radius: 4px; cursor: pointer; }
    .error { color: #a40000; margin-top: 16px; }
  </style>
</head>
<body>
<main>
  <h1>Grazioso Salvare Dashboard</h1>
  <form method="post" action="/login" autocomplete="on">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <label for="username">Username</label>
    <input id="username" name="username" maxlength="32" autocomplete="username" required autofocus>
    <label for="password">Password</label>
    <input id="password" name="password" type="password" maxlength="64"
           autocomplete="current-password" required>
    <button type="submit">Sign in</button>
    {% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
  </form>
</main>
</body>
</html>"""


def csrf_token():
    # one random token per session, the login and logout forms have to send it back
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def _csrf_ok():
    sent = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    # compare_digest so the check takes the same time no matter where they differ
    return bool(expected) and hmac.compare_digest(sent, expected)


def create_server(settings, user_store):
    server = Flask(__name__)
    server.config.update(
        SECRET_KEY=settings.secret_key,
        SESSION_COOKIE_NAME="gs_session",
        # JavaScript can't read the cookie, and other sites can't send it on a POST
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.cookie_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=settings.session_minutes),
        # small forms only, anything bigger is refused before it's read
        MAX_CONTENT_LENGTH=256 * 1024,
    )

    @server.before_request
    def require_login():
        if request.path in PUBLIC_PATHS:
            return None
        if session.get("username"):
            return None
        # dash's own requests get a 401 instead of a redirect page they can't use
        if request.path.startswith("/_dash") or request.path.startswith("/assets"):
            return jsonify({"error": "sign in required"}), 401
        return redirect("/login")

    @server.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        # pages with records on them shouldn't sit in the browser cache
        response.headers["Cache-Control"] = "no-store"
        return response

    @server.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            if session.get("username"):
                return redirect("/")
            return render_template_string(LOGIN_PAGE, csrf_token=csrf_token(), error=None)

        if not _csrf_ok():
            # a missing or wrong token means the form didn't come from this page
            session.clear()
            return render_template_string(LOGIN_PAGE, csrf_token=csrf_token(),
                                          error="Your session expired, please try again."), 400

        result = user_store.authenticate(request.form.get("username", ""),
                                         request.form.get("password", ""))
        if not result.ok:
            # log the attempt without the password, and only the address it came from
            log.warning("failed sign in from %s", request.remote_addr)
            return render_template_string(LOGIN_PAGE, csrf_token=csrf_token(),
                                          error=result.message), 401

        # start a fresh session on sign in so nothing from before carries over
        session.clear()
        session.permanent = True
        session["username"] = result.username
        session["role"] = result.role
        csrf_token()
        log.info("%s signed in as %s", result.username, result.role)
        return redirect("/")

    @server.route("/logout", methods=["POST"])
    def logout():
        # POST with the token, so another site can't sign someone out with a link
        if _csrf_ok():
            session.clear()
        return redirect("/login")

    return server
