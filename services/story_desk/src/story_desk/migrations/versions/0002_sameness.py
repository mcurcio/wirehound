"""Sameness: stories as the judge describes them, their subjects, the placement log, the judge versions, the finder's
and the reading-vectors' projections, and when the models last answered. Redone over PR 2's ``0002_meaning`` (never
released): no S1 story has a description, so ``members`` and ``stories`` are emptied and every held item is placed
again on its next event. The columns are ``story_desk.adapters.tables``'s; ``tests/test_migrations.py`` holds the two
together.

The extension has to be there already unless the login may create one: pgvector lets only a superuser."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"


def _audit() -> list[sa.Column[object]]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=200), nullable=False),
    ]


def upgrade() -> None:
    """``CREATE EXTENSION IF NOT EXISTS vector``; ``DELETE FROM members``, ``DELETE FROM stories``; ``stories`` gains
    ``summary``, ``description``, ``lead_reading`` (all not null, ``jsonb``); then ``subjects``, ``subject_aliases``,
    ``story_subjects``, ``judge_versions``, ``versions_in_force``, ``placements``, ``story_vectors``,
    ``reading_vectors``, ``model_answers``, each with the four audit columns."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("DELETE FROM members")
    op.execute("DELETE FROM stories")
    for column in ("summary", "description", "lead_reading"):
        op.add_column("stories", sa.Column(column, postgresql.JSONB(), nullable=False))
    op.create_table(
        "subjects",
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("named_under", sa.String(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("subject_id"),
    )
    op.create_table(
        "subject_aliases",
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(), nullable=False),
        sa.Column("added_under", sa.String(), nullable=False),
        *_audit(),
        sa.ForeignKeyConstraint(["subject_id"], ["subjects.subject_id"]),
        sa.PrimaryKeyConstraint("subject_id", "alias"),
    )
    op.create_table(
        "story_subjects",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        *_audit(),
        sa.ForeignKeyConstraint(["story_id"], ["stories.story_id"]),
        sa.ForeignKeyConstraint(["subject_id"], ["subjects.subject_id"]),
        sa.PrimaryKeyConstraint("story_id", "subject_id"),
    )
    op.create_table(
        "judge_versions",
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("guide", sa.String(), nullable=False),
        sa.Column("guide_fingerprint", sa.String(), nullable=False),
        sa.Column("examples", postgresql.JSONB(), nullable=False),
        sa.Column("examples_fingerprint", sa.String(), nullable=False),
        sa.Column("parent", sa.String(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        *_audit(),
        sa.PrimaryKeyConstraint("fingerprint"),
    )
    op.create_table(
        "versions_in_force",
        sa.Column("position", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        *_audit(),
        sa.ForeignKeyConstraint(["fingerprint"], ["judge_versions.fingerprint"]),
        sa.PrimaryKeyConstraint("position"),
    )
    op.create_table(
        "placements",
        sa.Column("placement_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("follows", sa.Uuid(), nullable=True),
        sa.Column("cause", sa.String(), nullable=False),
        sa.Column("judge_prompt", sa.String(), nullable=False),
        sa.Column("judge_model", sa.String(), nullable=False),
        sa.Column("judge_version", sa.String(), nullable=False),
        sa.Column("guide", sa.String(), nullable=False),
        sa.Column("example_set", sa.String(), nullable=False),
        sa.Column("examples_read", postgresql.JSONB(), nullable=False),
        sa.Column("finder", sa.String(), nullable=False),
        sa.Column("finder_mark", sa.BigInteger(), nullable=False),
        sa.Column("offered_stories", postgresql.JSONB(), nullable=False),
        sa.Column("offered_subjects", postgresql.JSONB(), nullable=False),
        sa.Column("offered_descriptions", postgresql.JSONB(), nullable=False),
        sa.Column("subjects", postgresql.JSONB(), nullable=False),
        *_audit(),
        sa.ForeignKeyConstraint(["judge_version"], ["judge_versions.fingerprint"]),
        sa.ForeignKeyConstraint(["story_id"], ["stories.story_id"]),
        sa.PrimaryKeyConstraint("placement_id"),
        sa.UniqueConstraint("position"),
    )
    op.create_table(
        "story_vectors",
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("vector", VECTOR(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        *_audit(),
        sa.ForeignKeyConstraint(["story_id"], ["stories.story_id"]),
        sa.PrimaryKeyConstraint("story_id"),
    )
    op.create_table(
        "reading_vectors",
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("reading", sa.String(), nullable=False),
        sa.Column("vector", VECTOR(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("model", "reading"),
    )
    op.create_table(
        "model_answers", sa.Column("name", sa.String(), nullable=False), *_audit(), sa.PrimaryKeyConstraint("name")
    )


_MADE = (
    "model_answers",
    "reading_vectors",
    "story_vectors",
    "placements",
    "versions_in_force",
    "judge_versions",
    "story_subjects",
    "subject_aliases",
    "subjects",
)


def downgrade() -> None:
    """Back to S1's tables: what the judge wrote goes, and with it every story (an S1 story has no description)."""
    for table in _MADE:
        op.drop_table(table)
    op.execute("DELETE FROM members")
    op.execute("DELETE FROM stories")
    for column in ("lead_reading", "description", "summary"):
        op.drop_column("stories", column)
