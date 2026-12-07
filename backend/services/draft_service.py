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

from backend.db.models.athlete import Athlete
from backend.db.models.league import League
from backend.db.models.league_member import LeagueMember
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.roster_pick import RosterPick
from backend.db.models.user import User
from backend.schemas.leagues import (
    AvailableEventSeed,
    AvailableItem,
    AvailableKind,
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
from backend.services.projection_service import (
    SeedEntry,
    TargetKind,
    seed_ranks_for_meet,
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


async def _picked_ids(
    session: AsyncSession, league_id: int
) -> tuple[set[int], set[int]]:
    stmt = (
        select(RosterPick.athlete_id, RosterPick.relay_entry_id)
        .join(RosterPick.league_member)
        .where(LeagueMember.league_id == league_id)
    )
    rows = (await session.execute(stmt)).all()
    athletes = {r.athlete_id for r in rows if r.athlete_id is not None}
    relays = {r.relay_entry_id for r in rows if r.relay_entry_id is not None}
    return athletes, relays


def _event_seed(entry: SeedEntry) -> AvailableEventSeed:
    return AvailableEventSeed(
        event_number=entry.event_number,
        event_name=entry.event_name,
        seed_time_cs=entry.seed_time_cs,
        seed_rank=entry.seed_rank,
    )


def _item_seeds(item: AvailableItem) -> list[AvailableEventSeed]:
    if item.events is not None:
        return item.events
    assert item.event is not None
    return [item.event]


def _pool_sort_key(item: AvailableItem) -> tuple[float, bool, int, int, bool]:
    """Projection desc, then best seed rank (unranked last), then lowest id, swimmers first."""
    ranks = [s.seed_rank for s in _item_seeds(item) if s.seed_rank is not None]
    best_rank = min(ranks) if ranks else None
    return (
        -item.projected_points,
        best_rank is None,
        best_rank or 0,
        item.id,
        item.kind != AvailableKind.SWIMMER,
    )


async def _available_pool(session: AsyncSession, league: League) -> list[AvailableItem]:
    """Every unpicked swimmer and (if enabled) relay in the league's meet, best first."""
    picked_athletes, picked_relays = await _picked_ids(session, league.id)

    seeds: dict[tuple[str, int], list[SeedEntry]] = {}
    for entry in await seed_ranks_for_meet(session, league.meet_id):
        if entry.kind == "relay" and not league.relays_enabled:
            continue
        picked = picked_relays if entry.kind == "relay" else picked_athletes
        if entry.target_id in picked:
            continue
        seeds.setdefault((entry.kind, entry.target_id), []).append(entry)

    athlete_ids = [target_id for kind, target_id in seeds if kind == "athlete"]
    relay_ids = [target_id for kind, target_id in seeds if kind == "relay"]
    athletes = {
        row.id: row
        for row in await session.execute(
            select(
                Athlete.id,
                Athlete.first_name,
                Athlete.last_name,
                Athlete.team_key,
                Athlete.team_display,
            ).where(Athlete.id.in_(athlete_ids))
        )
    }
    relays = {
        row.id: row
        for row in await session.execute(
            select(RelayEntry.id, RelayEntry.team_key, RelayEntry.team_display).where(
                RelayEntry.id.in_(relay_ids)
            )
        )
    }

    items: list[AvailableItem] = []
    for (kind, target_id), entries in seeds.items():
        entries.sort(key=lambda e: e.event_number)
        projected = sum(e.projected_points for e in entries)
        if kind == "athlete":
            athlete = athletes[target_id]
            items.append(
                AvailableItem(
                    kind=AvailableKind.SWIMMER,
                    id=target_id,
                    display_name=f"{athlete.first_name} {athlete.last_name}",
                    team_key=athlete.team_key,
                    team_display=athlete.team_display,
                    projected_points=projected,
                    events=[_event_seed(e) for e in entries],
                    event=None,
                )
            )
        else:
            relay = relays[target_id]
            [entry] = entries
            items.append(
                AvailableItem(
                    kind=AvailableKind.RELAY,
                    id=target_id,
                    display_name=f"{relay.team_display} {entry.event_name}",
                    team_key=relay.team_key,
                    team_display=relay.team_display,
                    projected_points=projected,
                    events=None,
                    event=_event_seed(entry),
                )
            )
    items.sort(key=_pool_sort_key)
    return items


async def choose_autopick(
    session: AsyncSession, league: League
) -> tuple[TargetKind, int] | None:
    """The top of the available list, or None if nothing is left."""
    pool = await _available_pool(session, league)
    if not pool:
        return None
    best = pool[0]
    return ("athlete" if best.kind == AvailableKind.SWIMMER else "relay", best.id)


async def list_available(
    session: AsyncSession,
    user: User,
    league_id: int,
    *,
    kind: AvailableKind | None = None,
    event_number: int | None = None,
    team_key: str | None = None,
    q: str | None = None,
) -> list[AvailableItem]:
    league = await load_league(session, league_id)
    if league is None:
        raise LeagueError(404, "League not found")
    require_membership(league, user.id)

    items = await _available_pool(session, league)
    if kind is not None:
        items = [i for i in items if i.kind == kind]
    if event_number is not None:
        items = [
            i for i in items if any(s.event_number == event_number for s in _item_seeds(i))
        ]
    if team_key:
        key = team_key.upper()
        items = [i for i in items if i.team_key == key]
    if q:
        needle = q.lower()
        items = [
            i
            for i in items
            if needle in i.display_name.lower() or needle in i.team_display.lower()
        ]
    return items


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
