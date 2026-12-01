from datetime import datetime, timedelta, timezone

import jwt
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.models import RefreshToken, User
from app.tests.conftest import VALID_USER


def login(client, user=VALID_USER):
    return client.post(
        "/api/auth/login", json={"email": user["email"], "password": user["password"]}
    )


# ---------- registration ----------
def test_register_success_hides_password(client):
    response = client.post("/api/auth/register", json=VALID_USER)
    assert response.status_code == 201
    body = response.json()
    assert body["success"] is True
    assert body["data"]["email"] == "alice@example.com"
    assert "password" not in body["data"] and "password_hash" not in body["data"]


def test_password_is_stored_hashed_with_argon2(client, registered_user, db_session):
    user = db_session.query(User).one()
    assert user.password_hash != VALID_USER["password"]
    assert user.password_hash.startswith("$argon2")


def test_register_duplicate_email_is_case_insensitive(client, registered_user):
    response = client.post(
        "/api/auth/register", json={**VALID_USER, "email": "ALICE@example.com"}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_register_rejects_weak_password(client):
    response = client.post("/api/auth/register", json={**VALID_USER, "password": "onlyletters"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_register_rejects_invalid_email(client):
    response = client.post("/api/auth/register", json={**VALID_USER, "email": "not-an-email"})
    assert response.status_code == 422


# ---------- login ----------
def test_login_success_returns_token_and_cookie(client, registered_user):
    response = login(client)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["token_type"] == "bearer" and data["access_token"]
    assert "refresh_token" in response.cookies
    assert "httponly" in response.headers["set-cookie"].lower()


def test_login_wrong_password_and_unknown_email_look_identical(client, registered_user):
    wrong_pw = client.post(
        "/api/auth/login", json={"email": VALID_USER["email"], "password": "WrongPass1"}
    )
    unknown = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "WrongPass1"}
    )
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json()["error"]["message"] == unknown.json()["error"]["message"]


# ---------- protected route / token validation ----------
def test_me_with_valid_token(client, auth_headers):
    response = client.get("/api/auth/me", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["data"]["email"] == VALID_USER["email"]


def test_me_without_token_is_401(client):
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["success"] is False


def test_me_with_garbage_token_is_401(client):
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert response.status_code == 401


def test_me_with_expired_token_is_401(client, registered_user, db_session):
    settings = get_settings()
    user = db_session.query(User).one()
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {"sub": str(user.id), "type": "access", "iat": now - timedelta(hours=2),
         "exp": now - timedelta(hours=1)},
        settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM,
    )
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401
    assert "expired" in response.json()["error"]["message"].lower()


def test_me_with_token_signed_by_wrong_key_is_401(client, registered_user, db_session):
    user = db_session.query(User).one()
    now = datetime.now(timezone.utc)
    forged = jwt.encode(
        {"sub": str(user.id), "type": "access", "iat": now, "exp": now + timedelta(hours=1)},
        "some-other-secret-key-of-sufficient-length-1234", algorithm="HS256",
    )
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_token_of_deleted_user_is_401(client, auth_headers, db_session):
    db_session.delete(db_session.query(User).one())
    db_session.commit()
    assert client.get("/api/auth/me", headers=auth_headers).status_code == 401


# ---------- refresh ----------
def test_refresh_rotates_token(client, registered_user):
    login(client)
    first_cookie = client.cookies.get("refresh_token")
    response = client.post("/api/auth/refresh")
    assert response.status_code == 200
    assert response.json()["data"]["access_token"]
    assert client.cookies.get("refresh_token") != first_cookie


def test_refresh_without_cookie_is_401(client):
    assert client.post("/api/auth/refresh").status_code == 401


def test_reusing_old_refresh_token_revokes_all_sessions(client, registered_user, db_session):
    login(client)
    old_cookie = client.cookies.get("refresh_token")
    assert client.post("/api/auth/refresh").status_code == 200  # rotates, old one revoked

    attacker = TestClient(app)
    attacker.cookies.set("refresh_token", old_cookie, path="/api/auth")
    reuse = attacker.post("/api/auth/refresh")
    assert reuse.status_code == 401

    # the legitimate (new) token is now revoked too
    assert client.post("/api/auth/refresh").status_code == 401
    assert db_session.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count() == 0


# ---------- logout ----------
def test_logout_revokes_refresh_token(client, registered_user, db_session):
    login(client)
    assert client.post("/api/auth/logout").status_code == 200
    assert db_session.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count() == 0
    assert client.post("/api/auth/refresh").status_code == 401


def test_logout_without_cookie_is_ok(client):
    assert client.post("/api/auth/logout").status_code == 200


# ---------- error format ----------
def test_unknown_route_uses_error_envelope(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["success"] is False
    assert "code" in response.json()["error"]
