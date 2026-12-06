"""Add leagues.relays_enabled

Revision ID: b6d2e8f4a1c9
Revises: f3a9c1e7b5d2
Create Date: 2026-12-06 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b6d2e8f4a1c9"
down_revision: Union[str, None] = "f3a9c1e7b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "leagues",
        sa.Column("relays_enabled", sa.Boolean(), server_default="true", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("leagues", "relays_enabled")
