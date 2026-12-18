"""Phase 8 completion: reply drafts to recruiter e-mails (sent only after approval).

Revision ID: 0009
Revises: 0008
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reply_drafts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email_id", sa.Integer, sa.ForeignKey("emails.id", ondelete="CASCADE"), index=True, nullable=False),
        sa.Column("application_id", sa.Integer, sa.ForeignKey("applications.id", ondelete="SET NULL"), index=True),
        sa.Column("to_addr", sa.String(320), nullable=False),
        sa.Column("subject", sa.String(500), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("attach_resume", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("generation_method", sa.String(60), nullable=False),
        sa.Column("qa_report", sa.JSON),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft", index=True),
        sa.Column("approved_at", sa.DateTime),
        sa.Column("approval_snapshot", sa.String(64)),
        sa.Column("gmail_draft_id", sa.String(100)),
        sa.Column("gmail_message_id", sa.String(100)),
        sa.Column("sent_at", sa.DateTime),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("reply_drafts")
