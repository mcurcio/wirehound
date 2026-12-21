"""The first tables: the profile's versions, feedback, the stories held with their verdicts, stored replies and waiting
work."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None


def _audit() -> list[sa.Column[object]]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "profiles",
        sa.Column("version", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("version"),
    )
    op.create_table(
        "feedback",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("story_version", sa.BigInteger(), nullable=False),
        sa.Column("reaction", sa.String(length=32), nullable=False),
        sa.Column("said_via", sa.String(length=32), nullable=False),
        sa.Column("said_at", sa.DateTime(timezone=True), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_feedback_said_at", "feedback", ["said_at"])
    op.create_table(
        "stories",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("told_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("headline", sa.String(), nullable=False),
        sa.Column("opening", postgresql.JSONB(), nullable=False),
        sa.Column("publisher", sa.String(), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("verdict_seq", sa.BigInteger(), nullable=True),
        sa.Column("verdict_story_version", sa.BigInteger(), nullable=True),
        sa.Column("verdict_profile_version", sa.Integer(), nullable=True),
        sa.Column("due", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("story_id"),
    )
    op.create_index("ix_stories_told_at", "stories", ["told_at"])
    op.create_table(
        "stored_replies",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index("ix_stored_replies_created_at", "stored_replies", ["created_at"])
    op.create_table(
        "waiting_work",
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lost", sa.Boolean(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("subject"),
    )
    op.create_index("ix_waiting_work_trigger", "waiting_work", ["trigger"])
