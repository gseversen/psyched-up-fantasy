"""Idempotent seed script for development users.

Every seeded user gets the password `password123` (reset on each run).

Meets, events, athletes and entries come from PDFs via `python -m workers.ingest_pdf`.

Usage:
    python -m backend.scripts.seed
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.config import get_settings
from backend.db.models.user import User
from backend.services.auth_service import hash_password

DEV_PASSWORD = "password123"

USERS: list[dict[str, str]] = [
    {"username": "alice", "email": "alice@example.com"},
    {"username": "bob", "email": "bob@example.com"},
    {"username": "carol", "email": "carol@example.com"},
    {"username": "dave", "email": "dave@example.com"},
    {"username": "eve", "email": "eve@example.com"},
    {"username": "frank", "email": "frank@example.com"},
]


async def _get_or_create_user(session: AsyncSession, data: dict[str, str]) -> User:
    stmt = select(User).where(User.username == data["username"])
    result = await session.execute(stmt)
    user = result.scalar_one_or_none()
    password_hash = hash_password(DEV_PASSWORD)
    if user is None:
        user = User(
            username=data["username"], email=data["email"], password_hash=password_hash
        )
        session.add(user)
    else:
        user.password_hash = password_hash
    await session.flush()
    return user


async def main() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        async with session.begin():
            users: list[User] = []
            for user_data in USERS:
                users.append(await _get_or_create_user(session, user_data))

    await engine.dispose()

    print("=== Seed complete ===")
    print(f"  Users (password: {DEV_PASSWORD}):")
    for user in users:
        print(f"    {user.id}: {user.username} <{user.email}>")


if __name__ == "__main__":
    asyncio.run(main())
