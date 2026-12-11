"""The unit of work over one ``Database``: a short transaction, its actor, an optional per-subject lock."""

from collections.abc import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from persistence.ports import Actor, TransactionScope
from persistence.sqlalchemy.audit import ACTOR_KEY
from persistence.sqlalchemy.database import Database, database_errors


class SqlUnitOfWork[S: TransactionScope]:
    """Satisfies ``persistence.ports.UnitOfWork[S]``. ``scope`` builds the service's repositories on the session.

    The subject lock is ``pg_advisory_xact_lock`` on a 64-bit hash of the subject, released at commit or rollback.
    Connection failures raise ``primitives.errors.Unavailable("database")``."""

    def __init__(self, database: Database, scope: Callable[[AsyncSession], S]) -> None:
        self._database = database
        self._scope = scope

    async def run[T](self, actor: Actor, work: Callable[[S], Awaitable[T]], *, subject: str | None = None) -> T:
        with database_errors():
            async with self._database.sessions() as session, session.begin():
                session.info[ACTOR_KEY] = actor
                if subject is not None:
                    # Taken before any read, so the transaction sees everything the previous holder committed.
                    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(subject, 0))))
                return await work(self._scope(session))
