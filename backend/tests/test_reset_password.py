import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.user import User
from backend.scripts.reset_password import reset_password
from backend.services.auth_service import hash_password, verify_password


@pytest_asyncio.fixture
async def user(session: AsyncSession) -> User:
    u = User(
        username="t2_reset",
        email="t2_reset@example.com",
        password_hash=hash_password("oldpassword"),
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_reset_password_sets_working_temporary_password(
    session: AsyncSession, user: User
):
    temporary = await reset_password(session, "t2_reset")
    assert temporary is not None
    assert len(temporary) >= 8
    assert verify_password(temporary, user.password_hash)


@pytest.mark.asyncio
async def test_reset_password_unknown_user_returns_none(session: AsyncSession):
    assert await reset_password(session, "t2_nobody") is None


@pytest.mark.asyncio
async def test_reset_password_invalidates_old_password(
    session: AsyncSession, user: User
):
    await reset_password(session, "t2_reset")
    assert not verify_password("oldpassword", user.password_hash)


@pytest.mark.asyncio
async def test_reset_password_twice_gives_different_passwords(
    session: AsyncSession, user: User
):
    first = await reset_password(session, "t2_reset")
    second = await reset_password(session, "t2_reset")
    assert first != second
    assert first is not None
    assert not verify_password(first, user.password_hash)
