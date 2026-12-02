"""Add leagues.pick_seconds

Revision ID: e8b2c4d6f0a1
Revises: d5f1a3b7c9e2
Create Date: 2026-12-02 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8b2c4d6f0a1"
down_revision: Union[str, None] = "d5f1a3b7c9e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "leagues",
        sa.Column("pick_seconds", sa.SmallInteger(), server_default="90", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("leagues", "pick_seconds")
