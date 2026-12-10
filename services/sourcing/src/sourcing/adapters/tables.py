"""Sourcing's tables (Alembic revisions under ``sourcing/migrations``). Every mapped class mixes in ``AuditMixin``.

``reads`` (read_id pk, source_id, outcome, accepted, refused counts) · ``source_health`` (source_id pk, last good
read, consecutive failures) · ``items`` (item_id pk, link unique, source_id, publisher) · ``sightings`` ((item_id,
read_id) pk) · ``evidence`` (item_id pk, revision, title, text, readable, fetched_at) · the shared tables."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

from persistence.sqlalchemy.tables import SharedTables


class SourcingBase(DeclarativeBase):
    metadata = MetaData()


SHARED: SharedTables
"""``add_shared_tables(SourcingBase.metadata)``, set at import in S1."""
