from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db.models.user import User
from backend.db.session import get_session
from backend.dependencies.user import get_current_user
from backend.schemas.auth import AuthUserResponse, LoginRequest, SignupRequest
from backend.services.auth_service import (
    SESSION_COOKIE,
    create_access_token,
    login,
    signup,
)
from backend.services.errors import AuthError

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _http_error(exc: AuthError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


def _set_session_cookie(response: Response, user: User) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=create_access_token(user.id),
        max_age=settings.jwt_expire_hours * 3600,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.post("/signup", response_model=AuthUserResponse, status_code=201)
async def handle_signup(
    payload: SignupRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> AuthUserResponse:
    try:
        user = await signup(session, payload)
    except AuthError as exc:
        _http_error(exc)
    await session.commit()
    _set_session_cookie(response, user)
    return AuthUserResponse.model_validate(user)


@router.post("/login", response_model=AuthUserResponse)
async def handle_login(
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> AuthUserResponse:
    try:
        user = await login(session, payload)
    except AuthError as exc:
        _http_error(exc)
    _set_session_cookie(response, user)
    return AuthUserResponse.model_validate(user)


@router.post("/logout", status_code=204)
async def handle_logout(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        secure=get_settings().cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.get("/me", response_model=AuthUserResponse)
async def handle_me(user: User = Depends(get_current_user)) -> AuthUserResponse:
    return AuthUserResponse.model_validate(user)
