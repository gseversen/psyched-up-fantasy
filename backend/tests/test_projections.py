from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.event import Event
from backend.db.models.meet import Meet
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.services.projection_service import (
    projected_points_for_meet,
    seed_ranks_for_meet,
)


class MeetBuilder:
    def __init__(self, session: AsyncSession, meet: Meet) -> None:
        self.session = session
        self.meet = meet
        self.now = datetime.now(timezone.utc)

    async def event(self, number: int, name: str, *, is_relay: bool = False) -> MeetEvent:
        event = Event(
            name=name,
            stroke="freestyle",
            distance=100,
            gender="M",
            is_relay=is_relay,
        )
        self.session.add(event)
        await self.session.flush()
        meet_event = MeetEvent(meet_id=self.meet.id, event_id=event.id, event_number=number)
        self.session.add(meet_event)
        await self.session.flush()
        return meet_event

    async def athlete(self, last_name: str) -> Athlete:
        athlete = Athlete(
            first_name="Swimmer",
            last_name=last_name,
            gender="M",
            team_display="Test Univ",
            team_key="TESTUNIV",
        )
        self.session.add(athlete)
        await self.session.flush()
        return athlete

    async def entry(
        self,
        meet_event: MeetEvent,
        athlete: Athlete,
        seed_time_cs: int | None,
        entry_status: str = "entered",
    ) -> None:
        self.session.add(
            MeetEntry(
                meet_event_id=meet_event.id,
                athlete_id=athlete.id,
                seed_time_cs=seed_time_cs,
                lane=None,
                entry_status=entry_status,
                source_hash=f"hash-{meet_event.id}-{athlete.id}",
                ingested_at=self.now,
            )
        )
        await self.session.flush()

    async def relay(
        self, meet_event: MeetEvent, team_key: str, seed_time_cs: int | None
    ) -> RelayEntry:
        relay = RelayEntry(
            meet_event_id=meet_event.id,
            team_key=team_key,
            team_display=team_key.title(),
            seed_time_cs=seed_time_cs,
            entry_status="entered",
            source_hash=f"relay-{meet_event.id}-{team_key}",
            ingested_at=self.now,
        )
        self.session.add(relay)
        await self.session.flush()
        return relay


async def _new_meet(session: AsyncSession, name: str) -> Meet:
    meet = Meet(name=name, start_date=date(2026, 3, 25), end_date=None)
    session.add(meet)
    await session.flush()
    return meet


@pytest_asyncio.fixture
async def builder(session: AsyncSession) -> MeetBuilder:
    return MeetBuilder(session, await _new_meet(session, "Projection Meet"))


@pytest.mark.asyncio
async def test_athlete_projection_sums_across_events(
    session: AsyncSession, builder: MeetBuilder
):
    free = await builder.event(1, "100 Freestyle")
    fly = await builder.event(4, "100 Butterfly")
    star = await builder.athlete("Star")
    other = await builder.athlete("Other")
    await builder.entry(free, star, 4100)
    await builder.entry(free, other, 4200)
    await builder.entry(fly, other, 4400)
    await builder.entry(fly, star, 4500)

    projections = await projected_points_for_meet(session, builder.meet.id)

    assert projections[("athlete", star.id)] == 20 + 17
    assert projections[("athlete", other.id)] == 17 + 20


@pytest.mark.asyncio
async def test_tied_seeds_split_points(session: AsyncSession, builder: MeetBuilder):
    free = await builder.event(1, "100 Freestyle")
    athletes = [await builder.athlete(name) for name in ["A", "B", "C", "D", "E"]]
    for athlete, seed in zip(athletes, [4100, 4200, 4300, 4300, 4400]):
        await builder.entry(free, athlete, seed)

    projections = await projected_points_for_meet(session, builder.meet.id)

    assert [projections[("athlete", a.id)] for a in athletes] == [20, 17, 15.5, 15.5, 14]


@pytest.mark.asyncio
async def test_null_seed_scores_zero_and_takes_no_rank(
    session: AsyncSession, builder: MeetBuilder
):
    free = await builder.event(1, "100 Freestyle")
    no_time = await builder.athlete("NoTime")
    seeded = await builder.athlete("Seeded")
    await builder.entry(free, no_time, None)
    await builder.entry(free, seeded, 4500)

    projections = await projected_points_for_meet(session, builder.meet.id)
    ranks = {e.target_id: e.seed_rank for e in await seed_ranks_for_meet(session, builder.meet.id)}

    assert projections[("athlete", no_time.id)] == 0
    assert projections[("athlete", seeded.id)] == 20
    assert ranks == {no_time.id: None, seeded.id: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["scr", "dns"])
async def test_scratched_entry_scores_zero_and_takes_no_rank(
    session: AsyncSession, builder: MeetBuilder, status: str
):
    free = await builder.event(1, "100 Freestyle")
    scratched = await builder.athlete("Scratched")
    seeded = await builder.athlete("Seeded")
    await builder.entry(free, scratched, 4000, entry_status=status)
    await builder.entry(free, seeded, 4500)

    projections = await projected_points_for_meet(session, builder.meet.id)

    assert projections[("athlete", scratched.id)] == 0
    assert projections[("athlete", seeded.id)] == 20


@pytest.mark.asyncio
async def test_relays_score_double_and_rank_separately(
    session: AsyncSession, builder: MeetBuilder
):
    medley = await builder.event(2, "200 Medley Relay", is_relay=True)
    free = await builder.event(1, "100 Freestyle")
    florida = await builder.relay(medley, "FLORIDA", 8190)
    texas = await builder.relay(medley, "TEXAS", 8215)
    swimmer = await builder.athlete("Swimmer")
    await builder.entry(free, swimmer, 4100)

    projections = await projected_points_for_meet(session, builder.meet.id)

    assert projections[("relay", florida.id)] == 40
    assert projections[("relay", texas.id)] == 34
    assert projections[("athlete", swimmer.id)] == 20


@pytest.mark.asyncio
async def test_other_meets_entries_are_ignored(session: AsyncSession, builder: MeetBuilder):
    other = MeetBuilder(session, await _new_meet(session, "Other Meet"))
    free = await builder.event(1, "100 Freestyle")
    other_free = await other.event(1, "100 Freestyle")
    here = await builder.athlete("Here")
    there = await other.athlete("There")
    await builder.entry(free, here, 4500)
    await other.entry(other_free, there, 4000)

    projections = await projected_points_for_meet(session, builder.meet.id)

    assert projections == {("athlete", here.id): 20}


@pytest.mark.asyncio
async def test_meet_without_entries_projects_nothing(
    session: AsyncSession, builder: MeetBuilder
):
    await builder.event(1, "100 Freestyle")
    assert await projected_points_for_meet(session, builder.meet.id) == {}
