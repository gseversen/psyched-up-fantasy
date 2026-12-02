"""Reset a user's password to a random temporary one and print it.

Usage:
    python -m backend.scripts.reset_password <username>
"""

import argparse
import asyncio
import secrets
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.config import get_settings
from backend.db.models.user import User
from backend.services.auth_service import hash_password


async def reset_password(session: AsyncSession, username: str) -> str | None:
    stmt = select(User).where(User.username == username)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        return None
    temporary = secrets.token_urlsafe(12)
    user.password_hash = hash_password(temporary)
    await session.flush()
    return temporary


async def main(username: str) -> int:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        async with session.begin():
            temporary = await reset_password(session, username)

    await engine.dispose()

    if temporary is None:
        print(f"No user named {username!r}", file=sys.stderr)
        return 1
    print(f"Temporary password for {username}: {temporary}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.username)))
