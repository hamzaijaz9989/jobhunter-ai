"""Shorten 'Remote (<long country list>)' vacancy locations stored before the Himalayas fix.

Data only, no schema change: 'Remote (A, B, C, ...)' with more than 4 countries becomes
'Remote (55 countries incl. Pakistan)'. The full list stays in each listing's raw source data.

Revision ID: 0006
Revises: 0005
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def short(loc: str) -> str | None:
    if not loc.startswith("Remote (") or not loc.endswith(")"):
        return None
    names = [n.strip() for n in loc[len("Remote ("):-1].split(",") if n.strip()]
    if len(names) <= 4:
        return None
    pk = " incl. Pakistan" if any("pakistan" in n.lower() for n in names) else ""
    return f"Remote ({len(names)} countries{pk})"


def upgrade() -> None:
    conn = op.get_bind()
    for rid, loc in conn.execute(sa.text("SELECT id, location FROM jobs WHERE location LIKE 'Remote (%'")).fetchall():
        new = short(loc or "")
        if new:
            conn.execute(sa.text("UPDATE jobs SET location = :l WHERE id = :i"), {"l": new, "i": rid})


def downgrade() -> None:
    pass
