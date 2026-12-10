"""``upsert_if_newer``: a copy keeps the highest version. One helper, never a WHERE clause per repository."""

from sqlalchemy import Integer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from persistence.ports import UpsertResult


class VersionedMixin:
    """Mapped classes holding a copy of another service's state, versioned by the owner."""

    version: Mapped[int] = mapped_column(Integer)


async def upsert_if_newer(session: AsyncSession, row: VersionedMixin) -> UpsertResult:
    """``INSERT ... ON CONFLICT (primary key) DO UPDATE ... WHERE excluded.version > current.version``.

    ``"stale"`` when the held version is equal or higher (a repeat or an out-of-order event: rule 6). Audit columns
    are stamped like any other write."""
    raise NotImplementedError
