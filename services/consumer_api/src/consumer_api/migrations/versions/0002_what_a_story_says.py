"""What an entry shows beside its headline. Stories held before say nothing of it, and changed when first seen."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column("view_stories", sa.Column("follows", sa.Uuid(), nullable=True))
    for name in ("summary", "folded_in"):
        op.add_column("view_stories", sa.Column(name, postgresql.JSONB(), nullable=False, server_default="[]"))
        op.alter_column("view_stories", name, server_default=None)
    op.add_column("view_stories", sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE view_stories SET changed_at = first_seen")
    op.alter_column("view_stories", "changed_at", nullable=False)
