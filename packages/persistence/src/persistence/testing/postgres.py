"""A throwaway Postgres for tests of a real adapter. Needs Docker and the development dependencies."""

import atexit
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from typing import Final

import psycopg
from psycopg import sql
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

POSTGRES_IMAGE: Final = (
    "pgvector/pgvector:0.8.7-pg18@sha256:38681dc6eaf55308e2a4c6de392d131652dcfac70e1263e35cd9b5ea3fe39782"
)


@contextmanager
def fresh_database() -> Iterator[SecretStr]:
    """An empty database of its own, as the ``postgresql+psycopg://`` URL ``connect`` takes; dropped afterwards.

    Databases share one server per test process, started on first use."""
    server = _server()
    name = f"test_{secrets.token_hex(8)}"
    admin = server.get_connection_url(driver=None)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield SecretStr(f"{server.get_connection_url().rpartition('/')[0]}/{name}")
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@cache
def _server() -> PostgresContainer:
    # In memory and without fsync: nothing outlives the tests, and no volume is left behind.
    server = (
        PostgresContainer(POSTGRES_IMAGE, password=secrets.token_urlsafe(24), driver="psycopg")
        .with_tmpfs_mount("/var/lib/postgresql")
        .with_command(["postgres", "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off"])
    )
    atexit.register(server.stop)
    return server.start()
