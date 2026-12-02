"""Add leagues.invite_code

Revision ID: d5f1a3b7c9e2
Revises: c4e8d2a1f6b3
Create Date: 2026-12-01 10:00:00.000000

"""
import secrets
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d5f1a3b7c9e2"
down_revision: Union[str, None] = "c4e8d2a1f6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Same alphabet as backend.services.league_service; copied so the migration
# does not depend on application code that may change later.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def upgrade() -> None:
    op.add_column("leagues", sa.Column("invite_code", sa.String(length=12), nullable=True))

    bind = op.get_bind()
    league_ids = bind.execute(sa.text("SELECT id FROM leagues")).scalars().all()
    for league_id in league_ids:
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        bind.execute(
            sa.text("UPDATE leagues SET invite_code = :code WHERE id = :id"),
            {"code": code, "id": league_id},
        )

    op.alter_column("leagues", "invite_code", nullable=False)
    op.create_unique_constraint("leagues_invite_code_key", "leagues", ["invite_code"])


def downgrade() -> None:
    op.drop_constraint("leagues_invite_code_key", "leagues", type_="unique")
    op.drop_column("leagues", "invite_code")
