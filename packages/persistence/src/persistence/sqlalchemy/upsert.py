"""``upsert_if_newer``: a copy keeps the highest version. One helper, never a WHERE clause per repository."""

from typing import cast

from sqlalchemy import BigInteger, Table, inspect
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, Mapper, mapped_column

from persistence.ports import UpsertResult
from persistence.sqlalchemy.audit import restamped

_STAMPS = frozenset({"created_at", "created_by", "updated_at", "updated_by"})


class VersionedMixin:
    """Mapped classes holding a copy of another service's state, versioned by the owner. A big integer: an owner may
    count in milliseconds."""

    version: Mapped[int] = mapped_column(BigInteger)


async def upsert_if_newer(session: AsyncSession, row: VersionedMixin) -> UpsertResult:
    """``INSERT ... ON CONFLICT (primary key) DO UPDATE ... WHERE excluded.version > current.version``.

    ``"stale"`` when the held version is equal or higher (a repeat or an out-of-order event: rule 6). Audit columns
    are stamped like any other write.

    ``row`` is a transient instance (never added to the session) and replaces the held one whole. An instance of the
    same record already loaded in this session is not refreshed."""
    mapper: Mapper[VersionedMixin] = inspect(type(row))
    table = cast("Table", mapper.local_table)
    keys = [column.name for column in mapper.primary_key]
    columns = {attribute.key: attribute.columns[0].name for attribute in mapper.column_attrs}
    held = inspect(row).dict
    statement = insert(table).values(
        {name: held[key] for key, name in columns.items() if key in held and name not in _STAMPS}
    )
    version = table.c.version
    replaced = {name: statement.excluded[name] for name in columns.values() if name not in _STAMPS and name not in keys}
    written = await session.execute(
        statement.on_conflict_do_update(
            index_elements=keys,
            set_=replaced | restamped(statement),
            where=statement.excluded.version > version,
        ).returning(version)
    )
    return "stale" if written.scalar_one_or_none() is None else "applied"
