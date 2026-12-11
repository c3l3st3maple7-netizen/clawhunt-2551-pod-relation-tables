"""one member company may appear only once per episode

Revision ID: 9f2b7c4d1e55
Revises: 56101905e85a
Create Date: 2026-12-11 23:10:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f2b7c4d1e55"
down_revision = "56101905e85a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_episode_guests_episode_member",
        "episode_guests",
        ["episode_id", "member_company_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND member_company_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_episode_guests_episode_member", table_name="episode_guests")
