"""Builders for meets with seeded entries, shared by projection/draft-pool tests."""

import re
from datetime import date, datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.event import Event
from backend.db.models.meet import Meet
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry


async def new_meet(session: AsyncSession, name: str) -> Meet:
    meet = Meet(name=name, start_date=date(2026, 3, 25), end_date=None)
    session.add(meet)
    await session.flush()
    return meet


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

    async def athlete(self, last_name: str, team_display: str = "Test Univ") -> Athlete:
        athlete = Athlete(
            first_name="Swimmer",
            last_name=last_name,
            gender="M",
            team_display=team_display,
            team_key=re.sub(r"[^A-Z0-9]", "", team_display.upper()),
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
