from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.league import League
from backend.db.models.league_member import LeagueMember
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.roster_pick import RosterPick
from backend.db.models.user import User
from backend.services.draft_service import choose_autopick
from backend.tests.builders import MeetBuilder, new_meet


@pytest_asyncio.fixture
async def builder(session: AsyncSession) -> MeetBuilder:
    return MeetBuilder(session, await new_meet(session, "Autopick Meet"))


@pytest_asyncio.fixture
async def league_member(session: AsyncSession, builder: MeetBuilder) -> LeagueMember:
    owner = User(username="autopick_owner", email="autopick_owner@example.com", password_hash="!")
    session.add(owner)
    await session.flush()
    league = League(
        name="Autopick League",
        meet_id=builder.meet.id,
        owner_id=owner.id,
        roster_size=32,
        invite_code="AUTOPK01",
    )
    session.add(league)
    await session.flush()
    member = LeagueMember(league_id=league.id, user_id=owner.id, role="owner")
    session.add(member)
    await session.flush()
    return member


async def _league(session: AsyncSession, member: LeagueMember) -> League:
    league = await session.get(League, member.league_id)
    assert league is not None
    return league


async def _pick(
    session: AsyncSession,
    member: LeagueMember,
    *,
    athlete: Athlete | None = None,
    relay: RelayEntry | None = None,
) -> None:
    count = await session.scalar(
        select(func.count()).where(RosterPick.league_member_id == member.id)
    )
    session.add(
        RosterPick(
            league_member_id=member.id,
            athlete_id=athlete.id if athlete else None,
            relay_entry_id=relay.id if relay else None,
            pick_number=count + 1,
            picked_at=datetime.now(timezone.utc),
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_autopick_takes_highest_projection(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    medley = await builder.event(2, "200 Medley Relay", is_relay=True)
    fast = await builder.athlete("Fast")
    await builder.entry(free, fast, 1900)
    relay = await builder.relay(medley, "FLORIDA", 8190)

    choice = await choose_autopick(session, await _league(session, league_member))

    assert choice == ("relay", relay.id)


@pytest.mark.asyncio
async def test_autopick_breaks_projection_tie_by_best_seed_rank(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    unseeded = await builder.athlete("Unseeded")
    eighteenth = await builder.athlete("Eighteenth")
    top_sixteen = [await builder.athlete(f"Top{i}") for i in range(16)]
    seventeenth = await builder.athlete("Seventeenth")
    await builder.entry(free, unseeded, None)
    await builder.entry(free, eighteenth, 2100)
    for i, athlete in enumerate(top_sixteen):
        await builder.entry(free, athlete, 1900 + i)
    await builder.entry(free, seventeenth, 2050)
    for athlete in top_sixteen:
        await _pick(session, league_member, athlete=athlete)

    choice = await choose_autopick(session, await _league(session, league_member))

    assert choice == ("athlete", seventeenth.id)


@pytest.mark.asyncio
async def test_autopick_breaks_seed_rank_tie_by_lowest_id(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    first = await builder.athlete("First")
    second = await builder.athlete("Second")
    await builder.entry(free, second, 1900)
    await builder.entry(free, first, 1900)

    choice = await choose_autopick(session, await _league(session, league_member))

    assert choice == ("athlete", min(first.id, second.id))


@pytest.mark.asyncio
async def test_autopick_skips_already_picked(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    fast = await builder.athlete("Fast")
    slow = await builder.athlete("Slow")
    await builder.entry(free, fast, 1900)
    await builder.entry(free, slow, 2000)
    await _pick(session, league_member, athlete=fast)

    choice = await choose_autopick(session, await _league(session, league_member))

    assert choice == ("athlete", slow.id)


@pytest.mark.asyncio
async def test_autopick_ignores_relays_when_disabled(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    medley = await builder.event(2, "200 Medley Relay", is_relay=True)
    slow = await builder.athlete("Slow")
    await builder.entry(free, slow, 2500)
    await builder.relay(medley, "FLORIDA", 8190)
    league = await _league(session, league_member)
    league.relays_enabled = False
    await session.flush()

    choice = await choose_autopick(session, league)

    assert choice == ("athlete", slow.id)


@pytest.mark.asyncio
async def test_autopick_returns_none_when_pool_empty(
    session: AsyncSession, builder: MeetBuilder, league_member: LeagueMember
):
    free = await builder.event(1, "50 Freestyle")
    only = await builder.athlete("Only")
    await builder.entry(free, only, 1900)
    await _pick(session, league_member, athlete=only)

    assert await choose_autopick(session, await _league(session, league_member)) is None
