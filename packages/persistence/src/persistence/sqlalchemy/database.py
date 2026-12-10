"""One database per service, one login each; the connection pool and session factory."""

from dataclasses import dataclass
from typing import final

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


@final
@dataclass(frozen=True, slots=True)
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    """Sessions whose flushes stamp audit columns (``persistence.sqlalchemy.audit``)."""

    async def dispose(self) -> None:
        raise NotImplementedError


def connect(url: SecretStr, *, pool_size: int = 5) -> Database:
    """``postgresql+psycopg://`` URL; installs audit stamping on the session factory. Does not connect yet."""
    raise NotImplementedError
