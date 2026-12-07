from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.user import User
from backend.db.session import get_session
from backend.dependencies.user import get_current_user
from backend.schemas.leagues import (
    AvailableItem,
    AvailableKind,
    DraftOrderRequest,
    DraftPickRequest,
    DraftStateResponse,
    LeagueCreateRequest,
    LeagueJoinRequest,
    LeagueMemberResponse,
    LeagueResponse,
    LeagueRosterResponse,
    LeagueUpdateRequest,
)
from backend.services.draft_service import (
    get_draft_state,
    get_roster,
    list_available,
    make_pick,
    randomize_draft_order,
    set_draft_order,
    start_draft,
)
from backend.services.errors import LeagueError
from backend.services.league_service import (
    create_league,
    get_league,
    join_league,
    list_members,
    list_my_leagues,
    update_league,
)

router = APIRouter(prefix="/api/v1/leagues", tags=["leagues"])


def _http_error(exc: LeagueError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("", response_model=LeagueResponse, status_code=201)
async def handle_create_league(
    payload: LeagueCreateRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> LeagueResponse:
    try:
        result = await create_league(session, user, payload)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.get("", response_model=list[LeagueResponse])
async def handle_list_my_leagues(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[LeagueResponse]:
    return await list_my_leagues(session, user)


@router.get("/{league_id}", response_model=LeagueResponse)
async def handle_get_league(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> LeagueResponse:
    try:
        return await get_league(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)


@router.patch("/{league_id}", response_model=LeagueResponse)
async def handle_update_league(
    league_id: int,
    payload: LeagueUpdateRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> LeagueResponse:
    try:
        result = await update_league(session, user, league_id, payload)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.post("/join", response_model=LeagueResponse)
async def handle_join_league(
    payload: LeagueJoinRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> LeagueResponse:
    try:
        result = await join_league(session, user, payload.invite_code)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.get("/{league_id}/members", response_model=list[LeagueMemberResponse])
async def handle_list_members(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[LeagueMemberResponse]:
    try:
        return await list_members(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)


@router.put("/{league_id}/draft/order", response_model=DraftStateResponse)
async def handle_set_draft_order(
    league_id: int,
    payload: DraftOrderRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DraftStateResponse:
    try:
        result = await set_draft_order(session, user, league_id, payload.user_ids)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.post("/{league_id}/draft/order/randomize", response_model=DraftStateResponse)
async def handle_randomize_draft_order(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DraftStateResponse:
    try:
        result = await randomize_draft_order(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.post("/{league_id}/draft/start", response_model=DraftStateResponse)
async def handle_start_draft(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DraftStateResponse:
    try:
        result = await start_draft(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.get("/{league_id}/draft/state", response_model=DraftStateResponse)
async def handle_draft_state(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DraftStateResponse:
    try:
        return await get_draft_state(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)


@router.get("/{league_id}/draft/available", response_model=list[AvailableItem])
async def handle_draft_available(
    league_id: int,
    kind: AvailableKind | None = None,
    event_number: int | None = None,
    team_key: str | None = None,
    q: str | None = None,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[AvailableItem]:
    try:
        return await list_available(
            session,
            user,
            league_id,
            kind=kind,
            event_number=event_number,
            team_key=team_key,
            q=q,
        )
    except LeagueError as exc:
        _http_error(exc)


@router.post("/{league_id}/draft/pick", response_model=DraftStateResponse)
async def handle_draft_pick(
    league_id: int,
    payload: DraftPickRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> DraftStateResponse:
    try:
        result = await make_pick(session, user, league_id, payload)
    except LeagueError as exc:
        _http_error(exc)
    await session.commit()
    return result


@router.get("/{league_id}/roster", response_model=LeagueRosterResponse)
async def handle_roster(
    league_id: int,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> LeagueRosterResponse:
    try:
        return await get_roster(session, user, league_id)
    except LeagueError as exc:
        _http_error(exc)
