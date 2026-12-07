"""Add relays: events.is_relay, relay_entries, relay picks

Revision ID: f3a9c1e7b5d2
Revises: e8b2c4d6f0a1
Create Date: 2026-12-06 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f3a9c1e7b5d2"
down_revision: Union[str, None] = "e8b2c4d6f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("is_relay", sa.Boolean(), server_default="false", nullable=False),
    )

    op.create_table(
        "relay_entries",
        sa.Column("meet_event_id", sa.BigInteger(), nullable=False),
        sa.Column("team_key", sa.String(length=128), nullable=False),
        sa.Column("team_display", sa.String(length=256), nullable=False),
        sa.Column("seed_time_cs", sa.Integer(), nullable=True),
        sa.Column("entry_status", sa.String(length=16), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(["meet_event_id"], ["meet_events.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meet_event_id", "team_key", name="uq_relay_entries_event_team"),
    )
    op.create_index(
        op.f("ix_relay_entries_meet_event_id"), "relay_entries", ["meet_event_id"], unique=False
    )

    op.alter_column("roster_picks", "athlete_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column("roster_picks", sa.Column("relay_entry_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "roster_picks_relay_entry_id_fkey",
        "roster_picks",
        "relay_entries",
        ["relay_entry_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_roster_picks_relay_entry_id"), "roster_picks", ["relay_entry_id"], unique=False
    )
    op.create_unique_constraint(
        "uq_roster_picks_member_relay", "roster_picks", ["league_member_id", "relay_entry_id"]
    )
    op.create_check_constraint(
        "ck_roster_picks_one_target",
        "roster_picks",
        "num_nonnulls(athlete_id, relay_entry_id) = 1",
    )


def downgrade() -> None:
    op.execute("DELETE FROM roster_picks WHERE relay_entry_id IS NOT NULL")
    op.drop_constraint("ck_roster_picks_one_target", "roster_picks", type_="check")
    op.drop_constraint("uq_roster_picks_member_relay", "roster_picks", type_="unique")
    op.drop_index(op.f("ix_roster_picks_relay_entry_id"), table_name="roster_picks")
    op.drop_constraint("roster_picks_relay_entry_id_fkey", "roster_picks", type_="foreignkey")
    op.drop_column("roster_picks", "relay_entry_id")
    op.alter_column("roster_picks", "athlete_id", existing_type=sa.BigInteger(), nullable=False)

    op.drop_index(op.f("ix_relay_entries_meet_event_id"), table_name="relay_entries")
    op.drop_table("relay_entries")

    op.drop_column("events", "is_relay")
