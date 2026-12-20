"""A story keeps its pictures, each a ``contracts.published.StoryPicture`` as ``news.story.changed.v2`` sends it, in
order. A story held before has none: its lead's picture arrives with its next version."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.add_column("view_stories", sa.Column("pictures", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.alter_column("view_stories", "pictures", server_default=None)
