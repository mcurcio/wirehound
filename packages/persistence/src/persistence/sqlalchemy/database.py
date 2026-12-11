"""One database per service, one login each; the connection pool and session factory."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final, final

from pydantic import SecretStr
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from persistence.sqlalchemy.audit import install_audit_stamping
from primitives.errors import Unavailable

_CONNECT_SECONDS: Final = 10
"""Bound on one connection attempt, well under the hop's request timeout."""


@final
@dataclass(frozen=True, slots=True)
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    """Sessions whose flushes stamp audit columns (``persistence.sqlalchemy.audit``)."""

    async def dispose(self) -> None:
        """Close every pooled connection."""
        await self.engine.dispose()


def connect(url: SecretStr, *, pool_size: int = 5) -> Database:
    """``postgresql+psycopg://`` URL; installs audit stamping on the session factory. Does not connect yet."""
    engine = create_async_engine(
        url.get_secret_value(),
        pool_size=pool_size,
        pool_pre_ping=True,
        # Outside text is a bound value here; an error message must not carry it into a log.
        hide_parameters=True,
        connect_args={"connect_timeout": _CONNECT_SECONDS},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    install_audit_stamping(sessions)
    return Database(engine=engine, sessions=sessions)


@contextmanager
def database_errors() -> Iterator[None]:
    """Turn "the database cannot serve this now" into ``Unavailable("database")``: no connection, a connection lost
    part-way, no free one in the pool, or a transaction the server aborted for another (a deadlock)."""
    try:
        yield
    except (OperationalError, InterfaceError, PoolTimeout) as error:
        raise Unavailable("database") from error
