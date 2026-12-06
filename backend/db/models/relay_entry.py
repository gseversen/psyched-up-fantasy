from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db.base import Base, BigIntPK

if TYPE_CHECKING:
    from backend.db.models.meet_event import MeetEvent
    from backend.db.models.roster_pick import RosterPick


class RelayEntry(BigIntPK, Base):
    __tablename__ = "relay_entries"
    __table_args__ = (
        UniqueConstraint(
            "meet_event_id", "team_key", name="uq_relay_entries_event_team"
        ),
    )

    meet_event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meet_events.id"), index=True, nullable=False
    )
    team_key: Mapped[str] = mapped_column(String(128), nullable=False)
    team_display: Mapped[str] = mapped_column(String(256), nullable=False)
    seed_time_cs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_status: Mapped[str] = mapped_column(String(16), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    meet_event: Mapped[MeetEvent] = relationship(back_populates="relay_entries")
    roster_picks: Mapped[list[RosterPick]] = relationship(
        back_populates="relay_entry", lazy="selectin"
    )
