"""``GET /v1/stories`` reads stories in the order they were told: an index on ``(told_at, story_id)``."""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_index("ix_view_stories_told_at_story_id", "view_stories", ["told_at", "story_id"])
