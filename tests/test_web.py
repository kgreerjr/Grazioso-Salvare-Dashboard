# ============================================================================
# Name        : test_web.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Tests for the sign in pages and the request guard, using the
#               Flask test client against the real Dash app
# ============================================================================

import os
import re

import pytest

from grazioso.dashboard import DashboardService, create_dashboard
from grazioso.web import create_server
from tests.conftest import ROOT, STAFF_PASSWORD, VIEWER_PASSWORD


@pytest.fixture
def web(settings, shelter, user_store):
    server = create_server(settings, user_store)
    create_dashboard(server, DashboardService(shelter, user_store), os.path.join(ROOT, "assets"))
    server.config["TESTING"] = True
    return server.test_client()


def _token(web):
    page = web.get("/login").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def _login(web, username, password):
    return web.post("/login", data={"username": username, "password": password,
                                    "csrf_token": _token(web)})


# test that the dashboard sends a signed out visitor to the login page
def test_dashboard_needs_login(web):
    response = web.get("/")
    assert response.status_code == 302 and response.headers["Location"].endswith("/login")


# test that dash's own endpoints and assets refuse a signed out request
@pytest.mark.parametrize("path", ["/_dash-layout", "/_dash-dependencies",
                                  "/assets/grazioso_salvare_logo.png"])
def test_dash_endpoints_need_login(web, path):
    assert web.get(path).status_code == 401


# test that a callback can't be called without signing in
def test_callback_needs_login(web):
    assert web.post("/_dash-update-component", json={}).status_code == 401


# test that the right password signs in and the dashboard loads
def test_login_success(web):
    response = _login(web, "kenny", STAFF_PASSWORD)
    assert response.status_code == 302 and response.headers["Location"].endswith("/")
    assert web.get("/").status_code == 200
    assert web.get("/_dash-layout").status_code == 200


# test that a wrong password stays on the login page with the generic message
def test_login_failure(web):
    response = _login(web, "kenny", "wrong password here!!")
    assert response.status_code == 401
    assert "Incorrect username or password." in response.get_data(as_text=True)


# test that a login without the csrf token is refused even with the right password
def test_login_needs_csrf(web):
    web.get("/login")
    response = web.post("/login", data={"username": "kenny", "password": STAFF_PASSWORD})
    assert response.status_code == 400
    assert web.get("/").status_code == 302


# test that user input on the login page is escaped, not run as html
def test_login_page_escapes(web, user_store, monkeypatch):
    from grazioso.auth import AuthResult
    monkeypatch.setattr(user_store, "authenticate",
                        lambda u, p: AuthResult(False, "<script>alert(1)</script>"))
    body = _login(web, "kenny", "x" * 20).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body


# test that sign out needs the token and actually ends the session
def test_logout(web):
    _login(web, "trainer", VIEWER_PASSWORD)
    web.post("/logout", data={"csrf_token": "wrong"})
    assert web.get("/").status_code == 200
    with web.session_transaction() as s:
        token = s["csrf_token"]
    web.post("/logout", data={"csrf_token": token})
    assert web.get("/").status_code == 302


# test that the staff panel is only in a staff member's layout
def test_staff_panel_only_for_staff(web):
    _login(web, "trainer", VIEWER_PASSWORD)
    assert "staff-panel" not in web.get("/_dash-layout").get_data(as_text=True)
    with web.session_transaction() as s:
        token = s["csrf_token"]
    web.post("/logout", data={"csrf_token": token})
    _login(web, "kenny", STAFF_PASSWORD)
    assert "staff-panel" in web.get("/_dash-layout").get_data(as_text=True)


# test that the session cookie is HttpOnly and SameSite, and pages get security headers
def test_cookie_and_headers(web):
    response = _login(web, "kenny", STAFF_PASSWORD)
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    page = web.get("/")
    assert page.headers["X-Frame-Options"] == "DENY"
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["Cache-Control"] == "no-store"
