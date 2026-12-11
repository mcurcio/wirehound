"""Reads, items, their sightings and evidence, and the shared tables (stored replies, waiting work)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "stored_replies",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        *_stamps("created"),
    )
    op.create_index("ix_stored_replies_created_at", "stored_replies", ["created_at"])
    op.create_table(
        "waiting_work",
        sa.Column("subject", sa.String(), primary_key=True),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False, index=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lost", sa.Boolean(), nullable=False),
        *_stamps("created", "updated"),
    )
    op.create_table(
        "reads",
        sa.Column("read_id", sa.String(), primary_key=True),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("accepted", sa.Integer(), nullable=False),
        sa.Column("refused", JSONB(), nullable=False),
        *_stamps("created", "updated"),
    )
    op.create_table(
        "items",
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("link", sa.String(), nullable=False, unique=True),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("publisher", sa.String(), nullable=False),
        *_stamps("created", "updated"),
    )
    op.create_table(
        "sightings",
        sa.Column("item_id", sa.String(), sa.ForeignKey("items.item_id"), primary_key=True),
        sa.Column("read_id", sa.String(), primary_key=True),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("sighted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps("created", "updated"),
    )
    op.create_table(
        "evidence",
        sa.Column("item_id", sa.String(), sa.ForeignKey("items.item_id"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("readable", sa.Boolean(), nullable=False),
        sa.Column("source_title", sa.Text(), nullable=False),
        sa.Column("source_title_since", sa.Integer(), nullable=False),
        sa.Column("source_titles", JSONB(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        *_stamps("created", "updated"),
    )


def _stamps(*prefixes: str) -> list[sa.Column[object]]:
    columns: list[sa.Column[object]] = []
    for prefix in prefixes:
        columns.append(sa.Column(f"{prefix}_at", sa.DateTime(timezone=True), nullable=False))
        columns.append(sa.Column(f"{prefix}_by", sa.String(200), nullable=False))
    return columns
