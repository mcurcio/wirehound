"""The first tables: each item's newest article revision with its last digest, the digested chunks, stored replies and
waiting work."""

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
        "articles",
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("article", postgresql.JSONB(), nullable=False),
        sa.Column("due", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("told", postgresql.JSONB(), nullable=True),
        *_audit(),
        sa.PrimaryKeyConstraint("item_id"),
    )
    op.create_index("ix_articles_due_read_at", "articles", ["read_at"], postgresql_where=sa.text("due"))
    op.create_table(
        "chunks",
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("made_by", sa.String(length=128), nullable=False),
        sa.Column("facts", postgresql.JSONB(), nullable=False),
        *_audit(),
        sa.PrimaryKeyConstraint("item_id", "key"),
    )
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
