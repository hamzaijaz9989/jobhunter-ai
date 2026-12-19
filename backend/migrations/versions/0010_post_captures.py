"""Screen capture of hiring posts (text only; screenshots are never stored).

Revision ID: 0010
Revises: 0009
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "post_captures",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("text_hash", sa.String(64), nullable=False, index=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("window_title", sa.String(200)),
        sa.Column("analysis", sa.JSON),
        sa.Column("status", sa.String(20), nullable=False, server_default="new", index=True),
        sa.Column("parts", sa.Integer, nullable=False, server_default="1"),
        sa.Column("task_id", sa.Integer),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("post_captures")
