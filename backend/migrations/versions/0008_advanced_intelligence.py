"""Phase 9: interview preparation, mock interview attempts, experiment tags.

Revision ID: 0008
Revises: 0007
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("applications") as b:
        b.add_column(sa.Column("experiment_tag", sa.String(60), nullable=True))
    op.create_table(
        "interview_preps",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("application_id", sa.Integer, sa.ForeignKey("applications.id", ondelete="CASCADE"), index=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("trigger", sa.String(120)),
        sa.Column("generation_method", sa.String(60), nullable=False),
        sa.Column("content", sa.JSON, nullable=False),
        sa.Column("qa_report", sa.JSON),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "mock_attempts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("prep_id", sa.Integer, sa.ForeignKey("interview_preps.id", ondelete="CASCADE"), index=True),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("feedback", sa.JSON),
        sa.Column("ai_feedback", sa.JSON),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("mock_attempts")
    op.drop_table("interview_preps")
    with op.batch_alter_table("applications") as b:
        b.drop_column("experiment_tag")
