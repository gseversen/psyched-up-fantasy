"""Snake-draft lifecycle for fantasy leagues.

Draft order is the owner's chosen order (set or randomized during `setup`)
or, if none is set, join order: `league_members.id` ascending (owner first,
then each joiner). Any join clears a chosen order. The order locks when the
draft starts.

Snake: round 0 is pick 1→N, round 1 is N→1, repeating until every member
has `roster_size` athletes.
"""

import random
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.db.models.league import League
from backend.db.models.league_member import LeagueMember
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.roster_pick import RosterPick
from backend.db.models.user import User
from backend.schemas.leagues import (
    DraftPickRequest,
    DraftStateResponse,
    LeagueRosterResponse,
    LeagueStatus,
    MemberRosterResponse,
    RosterPickResponse,
)
from backend.schemas.meets import AthleteSummary, RelaySummary
from backend.services.errors import LeagueError
from backend.services.league_service import (
    load_league,
    lock_league,
    require_membership,
)


def snake_drafter_user_id(draft_order: list[int], pick_number: int) -> int:
    """Return whose turn it is for a 1-based overall pick number."""
    n = len(draft_order)
    if n == 0:
        raise ValueError("draft_order is empty")
    index = pick_number - 1
    round_num = index // n
    pos = index % n
    if round_num % 2 == 0:
        return draft_order[pos]
    return draft_order[n - 1 - pos]


def _join_order(league: League) -> list[int]:
    return [m.user_id for m in sorted(league.members, key=lambda m: m.id)]


async def _picks_for_league(
    session: AsyncSession, league_id: int
) -> list[RosterPick]:
    stmt = (
        select(RosterPick)
        .join(RosterPick.league_member)
        .where(LeagueMember.league_id == league_id)
        .options(
            selectinload(RosterPick.athlete),
            selectinload(RosterPick.relay_entry)
            .selectinload(RelayEntry.meet_event)
            .selectinload(MeetEvent.event),
            selectinload(RosterPick.league_member).selectinload(LeagueMember.user),
        )
        .order_by(RosterPick.pick_number)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def _entered_athlete_ids(session: AsyncSession, meet_id: int) -> set[int]:
    stmt = (
        select(MeetEntry.athlete_id)
        .join(MeetEvent)
        .where(MeetEvent.meet_id == meet_id)
        .distinct()
    )
    result = await session.execute(stmt)
    return set(result.scalars().all())


async def _entered_relay_entry_ids(session: AsyncSession, meet_id: int) -> set[int]:
    stmt = (
        select(RelayEntry.id)
        .join(MeetEvent)
        .where(MeetEvent.meet_id == meet_id)
    )
    result = await session.execute(stmt)
    return set(result.scalars().all())


async def _build_state(
    session: AsyncSession, league: League
) -> DraftStateResponse:
    picks = await _picks_for_league(session, league.id)
    member_count = len(league.members)
    total_picks = league.roster_size * member_count
    picks_made = len(picks)
    order = list(league.draft_order or [])
    if not order and league.status == LeagueStatus.SETUP.value:
        order = _join_order(league)

    current_pick_number: int | None = None
    current_drafter_user_id: int | None = None
    if league.status == LeagueStatus.DRAFTING.value and picks_made < total_picks and order:
        current_pick_number = picks_made + 1
        current_drafter_user_id = snake_drafter_user_id(order, current_pick_number)

    entered = await _entered_athlete_ids(session, league.meet_id)
    entered_relays: set[int] = set()
    if league.relays_enabled:
        entered_relays = await _entered_relay_entry_ids(session, league.meet_id)
    picked_athletes = {p.athlete_id for p in picks}
    picked_relays = {p.relay_entry_id for p in picks}
    available = len(entered - picked_athletes) + len(entered_relays - picked_relays)

    return DraftStateResponse(
        league_id=league.id,
        status=LeagueStatus(league.status),
        current_pick_number=current_pick_number,
        current_drafter_user_id=current_drafter_user_id,
        picks_made=picks_made,
        total_picks=total_picks,
        available_count=available,
        draft_order=order,
        roster_size=league.roster_size,
    )


async def start_draft(
    session: AsyncSession, user: User, league_id: int
) -> DraftStateResponse:
    await lock_league(session, league_id)
    league = await load_league(session, league_id, expire=True)
    if league is None:
        raise LeagueError(404, "League not found")
    require_membership(league, user.id)
    if league.owner_id != user.id:
        raise LeagueError(403, "Only the owner can start the draft")
    if league.status != LeagueStatus.SETUP.value:
        raise LeagueError(409, "Draft has already started")
    if len(league.members) < 2:
        raise LeagueError(422, "At least 2 members are required to start the draft")

    league.draft_order = list(league.draft_order or _join_order(league))
    league.status = LeagueStatus.DRAFTING.value
    await session.flush()
    return await _build_state(session, league)


async def _lock_for_order_change(
    session: AsyncSession, user: User, league_id: int
) -> League:
    await lock_league(session, league_id)
    league = await load_league(session, league_id, expire=True)
    if league is None:
        raise LeagueError(404, "League not found")
    require_membership(league, user.id)
    if league.owner_id != user.id:
        raise LeagueError(403, "Only the owner can set the draft order")
    if league.status != LeagueStatus.SETUP.value:
        raise LeagueError(409, "Draft order is locked once the draft starts")
    return league


async def set_draft_order(
    session: AsyncSession, user: User, league_id: int, user_ids: list[int]
) -> DraftStateResponse:
    league = await _lock_for_order_change(session, user, league_id)
    member_ids = _join_order(league)
    if len(user_ids) != len(member_ids) or set(user_ids) != set(member_ids):
        raise LeagueError(422, "user_ids must list every league member exactly once")
    league.draft_order = list(user_ids)
    await session.flush()
    return await _build_state(session, league)


async def randomize_draft_order(
    session: AsyncSession, user: User, league_id: int
) -> DraftStateResponse:
    league = await _lock_for_order_change(session, user, league_id)
    order = _join_order(league)
    random.SystemRandom().shuffle(order)
    league.draft_order = order
    await session.flush()
    return await _build_state(session, league)


async def get_draft_state(
    session: AsyncSession, user: User, league_id: int
) -> DraftStateResponse:
    league = await load_league(session, league_id)
    if league is None:
        raise LeagueError(404, "League not found")
    require_membership(league, user.id)
    return await _build_state(session, league)


async def make_pick(
    session: AsyncSession, user: User, league_id: int, payload: DraftPickRequest
) -> DraftStateResponse:
    await lock_league(session, league_id)
    league = await load_league(session, league_id, expire=True)
    if league is None:
        raise LeagueError(404, "League not found")
    member = require_membership(league, user.id)

    if league.status == LeagueStatus.COMPLETE.value:
        raise LeagueError(409, "Draft is complete")
    if league.status != LeagueStatus.DRAFTING.value:
        raise LeagueError(409, "Draft has not started")

    picks = await _picks_for_league(session, league.id)
    order = list(league.draft_order or [])
    if not order:
        raise LeagueError(409, "Draft order is not set")

    next_pick = len(picks) + 1
    current_user_id = snake_drafter_user_id(order, next_pick)
    if user.id != current_user_id:
        raise LeagueError(403, "It is not your turn to pick")

    if payload.athlete_id is not None:
        entered = await _entered_athlete_ids(session, league.meet_id)
        if payload.athlete_id not in entered:
            raise LeagueError(422, "Athlete is not in the meet entry pool")
        if any(p.athlete_id == payload.athlete_id for p in picks):
            raise LeagueError(409, "Athlete has already been picked in this league")
    else:
        if not league.relays_enabled:
            raise LeagueError(422, "Relays are disabled in this league")
        entered_relays = await _entered_relay_entry_ids(session, league.meet_id)
        if payload.relay_entry_id not in entered_relays:
            raise LeagueError(422, "Relay is not in the meet entry pool")
        if any(p.relay_entry_id == payload.relay_entry_id for p in picks):
            raise LeagueError(409, "Relay has already been picked in this league")

    member_pick_count = sum(1 for p in picks if p.league_member_id == member.id)
    if member_pick_count >= league.roster_size:
        raise LeagueError(409, "Roster is already full")

    session.add(
        RosterPick(
            league_member_id=member.id,
            athlete_id=payload.athlete_id,
            relay_entry_id=payload.relay_entry_id,
            pick_number=next_pick,
            picked_at=datetime.now(timezone.utc),
        )
    )
    await session.flush()

    if next_pick >= league.roster_size * len(league.members):
        league.status = LeagueStatus.COMPLETE.value
        await session.flush()

    return await _build_state(session, league)


def _roster_pick_response(pick: RosterPick) -> RosterPickResponse:
    athlete = None
    if pick.athlete is not None:
        athlete = AthleteSummary(
            id=pick.athlete.id,
            first_name=pick.athlete.first_name,
            last_name=pick.athlete.last_name,
            team_display=pick.athlete.team_display,
        )
    relay = None
    if pick.relay_entry is not None:
        relay = RelaySummary(
            id=pick.relay_entry.id,
            event_name=pick.relay_entry.meet_event.event.name,
            team_display=pick.relay_entry.team_display,
            seed_time_cs=pick.relay_entry.seed_time_cs,
        )
    return RosterPickResponse(
        pick_number=pick.pick_number,
        picked_at=pick.picked_at,
        athlete=athlete,
        relay=relay,
    )


async def get_roster(
    session: AsyncSession, user: User, league_id: int
) -> LeagueRosterResponse:
    league = await load_league(session, league_id)
    if league is None:
        raise LeagueError(404, "League not found")
    require_membership(league, user.id)

    picks = await _picks_for_league(session, league.id)
    picks_by_member: dict[int, list[RosterPick]] = {}
    for pick in picks:
        picks_by_member.setdefault(pick.league_member_id, []).append(pick)

    members = sorted(league.members, key=lambda m: m.id)
    return LeagueRosterResponse(
        league_id=league.id,
        members=[
            MemberRosterResponse(
                user_id=m.user_id,
                username=m.user.username,
                role=m.role,
                picks=[_roster_pick_response(p) for p in picks_by_member.get(m.id, [])],
            )
            for m in members
        ],
    )
