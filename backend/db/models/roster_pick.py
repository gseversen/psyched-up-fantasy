from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db.base import Base, BigIntPK

if TYPE_CHECKING:
    from backend.db.models.league_member import LeagueMember
    from backend.db.models.athlete import Athlete
    from backend.db.models.relay_entry import RelayEntry


class RosterPick(BigIntPK, Base):
    __tablename__ = "roster_picks"
    __table_args__ = (
        UniqueConstraint(
            "league_member_id", "athlete_id", name="uq_roster_picks_member_athlete"
        ),
        UniqueConstraint(
            "league_member_id", "relay_entry_id", name="uq_roster_picks_member_relay"
        ),
        CheckConstraint(
            "num_nonnulls(athlete_id, relay_entry_id) = 1",
            name="ck_roster_picks_one_target",
        ),
    )

    league_member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("league_members.id"), index=True, nullable=False
    )
    athlete_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("athletes.id"), index=True, nullable=True
    )
    relay_entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("relay_entries.id"), index=True, nullable=True
    )
    pick_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    picked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    league_member: Mapped[LeagueMember] = relationship(back_populates="roster_picks")
    athlete: Mapped[Athlete | None] = relationship(back_populates="roster_picks")
    relay_entry: Mapped[RelayEntry | None] = relationship(
        back_populates="roster_picks"
    )
