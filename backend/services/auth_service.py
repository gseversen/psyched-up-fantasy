from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db.models.user import User
from backend.schemas.auth import LoginRequest, SignupRequest
from backend.services.errors import AuthError

SESSION_COOKIE = "session"
JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


def create_access_token(user_id: int) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(hours=settings.jwt_expire_hours),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALGORITHM)


async def get_user_from_token(session: AsyncSession, token: str) -> User | None:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError):
        return None
    return await session.get(User, user_id)


async def signup(session: AsyncSession, payload: SignupRequest) -> User:
    email = payload.email.lower()
    stmt = select(User).where(or_(User.username == payload.username, User.email == email))
    existing = (await session.execute(stmt)).scalars().all()
    if any(u.username == payload.username for u in existing):
        raise AuthError(409, "Username already taken")
    if existing:
        raise AuthError(409, "Email already registered")

    user = User(
        username=payload.username,
        email=email,
        password_hash=hash_password(payload.password),
    )
    session.add(user)
    await session.flush()
    return user


async def login(session: AsyncSession, payload: LoginRequest) -> User:
    identifier = payload.username_or_email
    stmt = select(User).where(
        or_(User.username == identifier, User.email == identifier.lower())
    )
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AuthError(401, "Invalid username/email or password")
    return user
