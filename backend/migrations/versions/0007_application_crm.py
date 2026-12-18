"""Application CRM (Phase 7): frozen application record, archive time, interview date.

Revision ID: 0007
Revises: 0006
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("applications") as b:
        b.add_column(sa.Column("record", sa.JSON(), nullable=True))
        b.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("interview_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("notes", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("applications") as b:
        for c in ("notes", "interview_at", "archived_at", "record"):
            b.drop_column(c)
