"""Add users.password_hash

Revision ID: c4e8d2a1f6b3
Revises: a7c3e91f4b2d
Create Date: 2026-11-30 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4e8d2a1f6b3"
down_revision: Union[str, None] = "a7c3e91f4b2d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # "!" is not a valid bcrypt hash, so backfilled users cannot log in until
    # they get a real password (seed or reset_password script).
    op.add_column(
        "users",
        sa.Column("password_hash", sa.String(length=128), server_default="!", nullable=False),
    )
    op.alter_column("users", "password_hash", server_default=None)


def downgrade() -> None:
    op.drop_column("users", "password_hash")
