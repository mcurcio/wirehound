"""Alembic's entry point for Sourcing's revisions (run by ``persistence.sqlalchemy.migrations.upgrade_to_head``)."""

from persistence.sqlalchemy.migrations import run_revisions
from sourcing.adapters.tables import SourcingBase

run_revisions(SourcingBase.metadata)
