"""Seed-based projections for a meet.

Within each meet event, entries with status `entered` and a seed time are
ranked by `seed_time_cs` ascending (ties share a rank) and scored with the
NCAA table; relays score double. Entries without a seed time or that are
scratched get no rank and 0 points. A swimmer's projection is the sum over
their events.
"""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.event import Event
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.services.scoring import competition_ranks, split_tied_points

RANKED_ENTRY_STATUS = "entered"

TargetKind = Literal["athlete", "relay"]


@dataclass(frozen=True)
class SeedEntry:
    kind: TargetKind
    target_id: int
    meet_event_id: int
    event_number: int
    event_name: str
    seed_time_cs: int | None
    seed_rank: int | None
    projected_points: float


def _rank_event(kind: TargetKind, rows: list[Row]) -> list[SeedEntry]:
    rankable = [
        (row.target_id, row.seed_time_cs)
        for row in rows
        if row.seed_time_cs is not None and row.entry_status == RANKED_ENTRY_STATUS
    ]
    ranks = competition_ranks(rankable)
    points = split_tied_points(ranks, is_relay=kind == "relay")
    rank_by_id = dict(ranks)
    return [
        SeedEntry(
            kind=kind,
            target_id=row.target_id,
            meet_event_id=row.meet_event_id,
            event_number=row.event_number,
            event_name=row.event_name,
            seed_time_cs=row.seed_time_cs,
            seed_rank=rank_by_id.get(row.target_id),
            projected_points=points.get(row.target_id, 0.0),
        )
        for row in rows
    ]


async def seed_ranks_for_meet(session: AsyncSession, meet_id: int) -> list[SeedEntry]:
    athlete_stmt = (
        select(
            MeetEntry.athlete_id.label("target_id"),
            MeetEntry.meet_event_id,
            MeetEntry.seed_time_cs,
            MeetEntry.entry_status,
            MeetEvent.event_number,
            Event.name.label("event_name"),
        )
        .join(MeetEvent, MeetEntry.meet_event_id == MeetEvent.id)
        .join(Event, MeetEvent.event_id == Event.id)
        .where(MeetEvent.meet_id == meet_id)
    )
    relay_stmt = (
        select(
            RelayEntry.id.label("target_id"),
            RelayEntry.meet_event_id,
            RelayEntry.seed_time_cs,
            RelayEntry.entry_status,
            MeetEvent.event_number,
            Event.name.label("event_name"),
        )
        .join(MeetEvent, RelayEntry.meet_event_id == MeetEvent.id)
        .join(Event, MeetEvent.event_id == Event.id)
        .where(MeetEvent.meet_id == meet_id)
    )

    entries: list[SeedEntry] = []
    for kind, stmt in (("athlete", athlete_stmt), ("relay", relay_stmt)):
        by_event: dict[int, list[Row]] = {}
        for row in (await session.execute(stmt)).all():
            by_event.setdefault(row.meet_event_id, []).append(row)
        for rows in by_event.values():
            entries.extend(_rank_event(kind, rows))
    return entries


async def projected_points_for_meet(
    session: AsyncSession, meet_id: int
) -> dict[tuple[TargetKind, int], float]:
    projections: dict[tuple[TargetKind, int], float] = {}
    for entry in await seed_ranks_for_meet(session, meet_id):
        key = (entry.kind, entry.target_id)
        projections[key] = projections.get(key, 0.0) + entry.projected_points
    return projections
