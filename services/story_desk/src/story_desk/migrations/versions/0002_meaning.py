"""What stories mean, their summaries and versions, and when the models last answered.

The extension has to be there already unless the login may create one: pgvector lets only a superuser."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

from checked_line.untrusted import UntrustedText
from story_desk.domain.versions import versions_named

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("stories", sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.alter_column("stories", "summary", server_default=None)
    op.add_column("stories", sa.Column("versions", postgresql.JSONB(), nullable=True))
    _name_versions()
    op.alter_column("stories", "versions", nullable=False)
    op.create_table(
        "story_vectors",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("vector", VECTOR(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(["story_id"], ["stories.story_id"]),
        sa.PrimaryKeyConstraint("story_id"),
    )
    op.create_table(
        "model_answers",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )


def _name_versions() -> None:
    """Of the stories there are: until this revision a story had one item and its title for a headline."""
    stories = sa.table(
        "stories", sa.column("story_id"), sa.column("headline"), sa.column("versions", postgresql.JSONB())
    )
    connection = op.get_bind()
    for story_id, headline in connection.execute(sa.select(stories.c.story_id, stories.c.headline)).all():
        named = sorted(versions_named(UntrustedText(headline)))
        connection.execute(sa.update(stories).where(stories.c.story_id == story_id).values(versions=[named]))
