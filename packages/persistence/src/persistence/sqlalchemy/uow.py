"""The unit of work over one ``Database``: a short transaction, its actor, an optional per-subject lock."""

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from persistence.ports import Actor, TransactionScope
from persistence.sqlalchemy.database import Database


class SqlUnitOfWork[S: TransactionScope]:
    """Satisfies ``persistence.ports.UnitOfWork[S]``. ``scope`` builds the service's repositories on the session.

    The subject lock is ``pg_advisory_xact_lock`` on a 64-bit hash of the subject, released at commit or rollback.
    Connection failures raise ``primitives.errors.Unavailable("database")``."""

    def __init__(self, database: Database, scope: Callable[[AsyncSession], S]) -> None:
        raise NotImplementedError

    async def run[T](self, actor: Actor, work: Callable[[S], Awaitable[T]], *, subject: str | None = None) -> T:
        raise NotImplementedError
