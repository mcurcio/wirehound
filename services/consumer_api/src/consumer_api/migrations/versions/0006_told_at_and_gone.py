"""An entry's ``updated`` is when its version was told (``StoryChanged.told_at``), so a quiet record leaves it: the
column ``changed_at`` becomes ``told_at``, its values kept until each story's next record. ``gone_stories`` holds the
stories that are no more (``StoryGone``)."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.alter_column("view_stories", "changed_at", new_column_name="told_at")
    op.create_table(
        "gone_stories",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("merged_into", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("story_id"),
    )
