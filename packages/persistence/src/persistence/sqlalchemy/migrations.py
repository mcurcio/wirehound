"""Alembic, run by the operator command ``<cli> migrate <service>`` before the service starts (never at app start)."""

from pathlib import Path

from alembic import command, context
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import Connection, MetaData, create_engine, func, select

_CONNECTION = "connection"

_ONE_AT_A_TIME = 0x6D69_6772_6174_65
"""The advisory lock every ``migrate`` of a database takes (any fixed number; this one spells "migrate")."""


def upgrade_to_head(url: SecretStr, script_location: Path) -> None:
    """Apply every revision in ``script_location`` (the service's ``migrations`` directory), in one transaction. A
    second run at the same moment (a retried job) waits for the first and finds nothing left to do."""
    config = Config()
    config.set_main_option("script_location", str(script_location).replace("%", "%%"))
    engine = create_engine(url.get_secret_value(), hide_parameters=True)
    try:
        with engine.begin() as connection:
            connection.execute(select(func.pg_advisory_xact_lock(_ONE_AT_A_TIME)))
            # Handed over open, so the URL never passes through Alembic's configuration.
            config.attributes[_CONNECTION] = connection
            command.upgrade(config, "head")
    finally:
        engine.dispose()


def run_revisions(metadata: MetaData) -> None:
    """The whole body of a service's ``migrations/env.py``: run the revisions on :func:`upgrade_to_head`'s
    connection. Revisions are written by hand; each service's tests compare what they build with ``metadata``."""
    connection: Connection = context.config.attributes[_CONNECTION]
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
