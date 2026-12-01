from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import jwt
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db.models.user import User
from backend.services.auth_service import hash_password, verify_password


@pytest_asyncio.fixture
async def existing_user(session: AsyncSession) -> User:
    user = User(
        username="t2_existing",
        email="t2_existing@example.com",
        password_hash=hash_password("password123"),
    )
    session.add(user)
    await session.flush()
    return user


def _signup_body(**overrides: str) -> dict[str, str]:
    body = {
        "username": "t2_newuser",
        "email": "t2_newuser@example.com",
        "password": "password123",
    }
    body.update(overrides)
    return body


def test_verify_password_accepts_correct_password():
    hashed = hash_password("password123")
    assert hashed != "password123"
    assert verify_password("password123", hashed)


def test_verify_password_rejects_wrong_password():
    assert not verify_password("password124", hash_password("password123"))


def test_verify_password_rejects_unusable_hash():
    assert not verify_password("password123", "!")


def test_verify_password_rejects_overlong_password():
    assert not verify_password("x" * 73, hash_password("password123"))


@pytest.mark.asyncio
async def test_signup_creates_user_and_sets_cookie(
    client: AsyncClient, session: AsyncSession
):
    resp = await client.post(
        "/api/v1/auth/signup",
        json=_signup_body(email="T2_NewUser@Example.com"),
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["username"] == "t2_newuser"
    assert data["email"] == "t2_newuser@example.com"
    assert set(data) == {"id", "username", "email"}

    set_cookie = resp.headers["set-cookie"].lower()
    assert set_cookie.startswith("session=")
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/" in set_cookie

    user = (
        await session.execute(select(User).where(User.username == "t2_newuser"))
    ).scalar_one()
    assert user.password_hash != "password123"
    assert verify_password("password123", user.password_hash)


@pytest.mark.asyncio
async def test_signup_duplicate_username_returns_409(
    client: AsyncClient, existing_user: User
):
    resp = await client.post(
        "/api/v1/auth/signup",
        json=_signup_body(username=existing_user.username),
    )
    assert resp.status_code == 409
    assert "set-cookie" not in resp.headers


@pytest.mark.asyncio
async def test_signup_duplicate_email_returns_409(
    client: AsyncClient, existing_user: User
):
    resp = await client.post(
        "/api/v1/auth/signup",
        json=_signup_body(email=existing_user.email.upper()),
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"password": "short"},
        {"password": "x" * 73},
        {"username": "ab"},
        {"username": "bad-name!"},
        {"email": "not-an-email"},
    ],
)
async def test_signup_invalid_input_returns_422(
    client: AsyncClient, overrides: dict[str, str]
):
    resp = await client.post("/api/v1/auth/signup", json=_signup_body(**overrides))
    assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", ["t2_existing", "T2_Existing@Example.com"])
async def test_login_with_username_or_email_sets_cookie(
    client: AsyncClient, existing_user: User, identifier: str
):
    resp = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": identifier, "password": "password123"},
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == existing_user.id
    assert resp.headers["set-cookie"].startswith("session=")


@pytest.mark.asyncio
async def test_login_wrong_password_returns_401(
    client: AsyncClient, existing_user: User
):
    resp = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": existing_user.username, "password": "wrongpass"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid username/email or password"
    assert "set-cookie" not in resp.headers


@pytest.mark.asyncio
async def test_login_unknown_user_returns_401(client: AsyncClient):
    resp = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "t2_nobody", "password": "password123"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid username/email or password"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"password": "password123"},
        {"username_or_email": "t2_existing"},
        {"username_or_email": "", "password": "password123"},
    ],
)
async def test_login_missing_fields_returns_422(
    client: AsyncClient, body: dict[str, str]
):
    resp = await client.post("/api/v1/auth/login", json=body)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_logout_clears_cookie(client: AsyncClient):
    resp = await client.post("/api/v1/auth/logout")
    assert resp.status_code == 204
    set_cookie = resp.headers["set-cookie"].lower()
    assert set_cookie.startswith("session=")
    assert "max-age=0" in set_cookie


@pytest.mark.asyncio
async def test_me_with_valid_cookie_returns_user(
    client: AsyncClient,
    existing_user: User,
    auth_headers: Callable[[User], dict[str, str]],
):
    resp = await client.get("/api/v1/auth/me", headers=auth_headers(existing_user))
    assert resp.status_code == 200
    assert resp.json() == {
        "id": existing_user.id,
        "username": "t2_existing",
        "email": "t2_existing@example.com",
    }


@pytest.mark.asyncio
async def test_me_without_cookie_returns_401(client: AsyncClient):
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Not authenticated"


@pytest.mark.asyncio
async def test_me_with_garbage_token_returns_401(client: AsyncClient):
    resp = await client.get(
        "/api/v1/auth/me", headers={"Cookie": "session=not-a-jwt"}
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid or expired session"


@pytest.mark.asyncio
async def test_me_with_expired_token_returns_401(
    client: AsyncClient, existing_user: User
):
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    token = jwt.encode(
        {"sub": str(existing_user.id), "iat": past - timedelta(hours=1), "exp": past},
        get_settings().jwt_secret,
        algorithm="HS256",
    )
    resp = await client.get("/api/v1/auth/me", headers={"Cookie": f"session={token}"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_me_with_token_signed_by_other_secret_returns_401(
    client: AsyncClient, existing_user: User
):
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    token = jwt.encode(
        {"sub": str(existing_user.id), "exp": future},
        "some-other-secret-that-is-long-enough",
        algorithm="HS256",
    )
    resp = await client.get("/api/v1/auth/me", headers={"Cookie": f"session={token}"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_signup_then_me_then_logout(client: AsyncClient):
    signup = await client.post("/api/v1/auth/signup", json=_signup_body())
    assert signup.status_code == 201

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "t2_newuser"

    logout = await client.post("/api/v1/auth/logout")
    assert logout.status_code == 204

    after = await client.get("/api/v1/auth/me")
    assert after.status_code == 401
