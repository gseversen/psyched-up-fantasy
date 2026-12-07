from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.event import Event
from backend.db.models.league import League
from backend.db.models.league_member import LeagueMember
from backend.db.models.meet import Meet
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.roster_pick import RosterPick
from backend.db.models.user import User


@pytest_asyncio.fixture
async def relay_setup(
    session: AsyncSession,
) -> tuple[LeagueMember, Athlete, RelayEntry]:
    """A league member, an athlete, and a relay entry in the league's meet."""
    owner = User(username="relay_owner", email="relay_owner@example.com", password_hash="!")
    session.add(owner)
    meet = Meet(name="Relay Test Meet", start_date=date(2026, 3, 1), end_date=None)
    session.add(meet)
    relay_event = Event(
        name="200 Medley Relay", stroke="medley", distance=200, gender="M", is_relay=True
    )
    session.add(relay_event)
    await session.flush()

    meet_event = MeetEvent(meet_id=meet.id, event_id=relay_event.id, event_number=2)
    league = League(name="Relay League", meet_id=meet.id, owner_id=owner.id, invite_code="RELAYLG1")
    session.add_all([meet_event, league])
    await session.flush()

    member = LeagueMember(league_id=league.id, user_id=owner.id, role="owner")
    athlete = Athlete(
        first_name="Swimmer", last_name="Relay", gender="M", team_display="Florida", team_key="FLORIDA"
    )
    relay = RelayEntry(
        meet_event_id=meet_event.id,
        team_key="FLORIDA",
        team_display="Florida",
        seed_time_cs=8190,
        entry_status="entered",
        source_hash="relay-hash",
        ingested_at=datetime.now(timezone.utc),
    )
    session.add_all([member, athlete, relay])
    await session.flush()
    return member, athlete, relay


def _pick(member: LeagueMember, pick_number: int, **target: int | None) -> RosterPick:
    return RosterPick(
        league_member_id=member.id,
        pick_number=pick_number,
        picked_at=datetime.now(timezone.utc),
        **target,
    )


@pytest.mark.asyncio
async def test_event_is_relay_defaults_false(session: AsyncSession):
    event = Event(name="50 Freestyle", stroke="freestyle", distance=50, gender="M")
    session.add(event)
    await session.flush()
    await session.refresh(event)
    assert event.is_relay is False


@pytest.mark.asyncio
async def test_pick_with_exactly_one_target_is_accepted(
    session: AsyncSession, relay_setup: tuple[LeagueMember, Athlete, RelayEntry]
):
    member, athlete, relay = relay_setup
    session.add_all([
        _pick(member, 1, athlete_id=athlete.id),
        _pick(member, 2, relay_entry_id=relay.id),
    ])
    await session.flush()


@pytest.mark.asyncio
async def test_pick_with_both_targets_rejected_by_db(
    session: AsyncSession, relay_setup: tuple[LeagueMember, Athlete, RelayEntry]
):
    member, athlete, relay = relay_setup
    with pytest.raises(IntegrityError, match="ck_roster_picks_one_target"):
        async with session.begin_nested():
            session.add(_pick(member, 1, athlete_id=athlete.id, relay_entry_id=relay.id))
            await session.flush()


@pytest.mark.asyncio
async def test_pick_with_no_target_rejected_by_db(
    session: AsyncSession, relay_setup: tuple[LeagueMember, Athlete, RelayEntry]
):
    member, _athlete, _relay = relay_setup
    with pytest.raises(IntegrityError, match="ck_roster_picks_one_target"):
        async with session.begin_nested():
            session.add(_pick(member, 1))
            await session.flush()


@pytest.mark.asyncio
async def test_same_relay_twice_for_member_rejected_by_db(
    session: AsyncSession, relay_setup: tuple[LeagueMember, Athlete, RelayEntry]
):
    member, _athlete, relay = relay_setup
    session.add(_pick(member, 1, relay_entry_id=relay.id))
    await session.flush()
    with pytest.raises(IntegrityError, match="uq_roster_picks_member_relay"):
        async with session.begin_nested():
            session.add(_pick(member, 2, relay_entry_id=relay.id))
            await session.flush()


@pytest.mark.asyncio
async def test_duplicate_relay_entry_for_team_rejected_by_db(
    session: AsyncSession, relay_setup: tuple[LeagueMember, Athlete, RelayEntry]
):
    _member, _athlete, relay = relay_setup
    with pytest.raises(IntegrityError, match="uq_relay_entries_event_team"):
        async with session.begin_nested():
            session.add(
                RelayEntry(
                    meet_event_id=relay.meet_event_id,
                    team_key="FLORIDA",
                    team_display="Florida",
                    seed_time_cs=8200,
                    entry_status="entered",
                    source_hash="other-hash",
                    ingested_at=datetime.now(timezone.utc),
                )
            )
            await session.flush()
