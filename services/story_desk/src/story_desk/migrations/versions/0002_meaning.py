"""What stories mean and their summaries.

The extension has to be there already unless the login may create one: pgvector lets only a superuser."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("stories", sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.alter_column("stories", "summary", server_default=None)
    op.create_table(
        "story_vectors",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("vector", VECTOR(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("versions", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(["story_id"], ["stories.story_id"]),
        sa.PrimaryKeyConstraint("story_id"),
    )
