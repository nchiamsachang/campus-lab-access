from datetime import UTC, datetime, timedelta
from functools import cache

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.auth import SESSION_COOKIE, token_hash
from app.db import get_db
from app.main import app
from app.models import StaffAccount, StaffSession
from app.passwords import hash_password, verify_password

PASSWORD = "correct horse battery"


@cache
def password_hash() -> str:
    # hashing is slow on purpose, so do it once for the whole run
    return hash_password(PASSWORD)


@pytest.fixture
def staff(db_session):
    accounts = {
        "admin": StaffAccount(username="admin_ada", role="admin"),
        "issuer": StaffAccount(
            username="safety_sam", role="issuer", issuer_type="safety_training"
        ),
        "disabled": StaffAccount(username="old_otto", role="admin", is_active=False),
    }
    for account in accounts.values():
        account.password_hash = password_hash()
        db_session.add(account)
    db_session.commit()
    return accounts


def login(client, username, password=PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


def test_password_is_hashed_with_argon2():
    stored = password_hash()
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored
    assert verify_password(stored, PASSWORD)
    assert not verify_password(stored, "wrong password")
    assert not verify_password("not-a-hash", PASSWORD)
    assert not verify_password(None, PASSWORD)


def test_login_with_correct_password(client, staff):
    r = login(client, "admin_ada")
    assert r.status_code == 200
    assert r.json() == {"username": "admin_ada", "role": "admin", "issuer_type": None}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_login_ignores_username_case(client, staff):
    assert login(client, "  Admin_Ada ").status_code == 200


def test_login_with_wrong_password(client, staff):
    r = login(client, "admin_ada", "wrong password")
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid username or password"}
    assert "set-cookie" not in r.headers


def test_login_with_unknown_user(client, staff):
    r = login(client, "nobody_nina")
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid username or password"}
    assert "set-cookie" not in r.headers


def test_login_with_disabled_account(client, staff):
    r = login(client, "old_otto")
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid username or password"}


def test_session_token_is_stored_hashed(client, staff, db_session):
    login(client, "admin_ada")
    token = client.cookies[SESSION_COOKIE]
    stored = db_session.scalars(select(StaffSession.token_hash)).all()
    assert stored == [token_hash(token)]
    assert token not in stored


def test_me_with_session(client, staff):
    login(client, "safety_sam")
    r = client.get("/auth/me")
    assert r.status_code == 200
    assert r.json()["issuer_type"] == "safety_training"


def test_me_without_session(client, staff):
    r = client.get("/auth/me")
    assert r.status_code == 401


def test_me_with_made_up_token(client, staff):
    client.cookies.set(SESSION_COOKIE, "made-up-token")
    assert client.get("/auth/me").status_code == 401


def test_me_with_expired_session(client, staff, db_session):
    now = datetime.now(UTC)
    db_session.add(
        StaffSession(
            token_hash=token_hash("old-token"),
            staff_id=staff["admin"].id,
            created_at=now - timedelta(hours=9),
            expires_at=now - timedelta(hours=1),
        )
    )
    db_session.commit()
    client.cookies.set(SESSION_COOKIE, "old-token")
    assert client.get("/auth/me").status_code == 401


def test_session_stops_working_when_account_disabled(client, staff, db_session):
    login(client, "admin_ada")
    staff["admin"].is_active = False
    db_session.commit()
    assert client.get("/auth/me").status_code == 401


def test_logout_ends_the_session(client, staff):
    login(client, "admin_ada")
    token = client.cookies[SESSION_COOKIE]
    assert client.post("/auth/logout").status_code == 204
    # replaying the old cookie must not work either
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/auth/me").status_code == 401


def test_admin_endpoint_allows_admin(client, staff):
    login(client, "admin_ada")
    r = client.get("/admin/staff")
    assert r.status_code == 200
    assert [row["username"] for row in r.json()] == ["admin_ada", "old_otto", "safety_sam"]
    assert all("password_hash" not in row for row in r.json())


def test_admin_endpoint_refuses_issuer(client, staff):
    login(client, "safety_sam")
    assert client.get("/admin/staff").status_code == 403


def test_admin_endpoint_refuses_no_session(client, staff):
    assert client.get("/admin/staff").status_code == 401


class BrokenSession:
    """stands in for a database that cannot be reached"""

    def _fail(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    scalar = scalars = execute = commit = _fail


@pytest.fixture
def broken_db_client():
    app.dependency_overrides[get_db] = lambda: BrokenSession()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_login_fails_closed_when_database_is_down(broken_db_client):
    r = login(broken_db_client, "admin_ada")
    assert r.status_code == 503
    assert "set-cookie" not in r.headers


def test_protected_endpoint_fails_closed_when_database_is_down(broken_db_client):
    broken_db_client.cookies.set(SESSION_COOKIE, "any-token")
    assert broken_db_client.get("/auth/me").status_code == 503
    assert broken_db_client.get("/admin/staff").status_code == 503
