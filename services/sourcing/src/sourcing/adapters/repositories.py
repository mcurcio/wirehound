"""SQLAlchemy repositories and the transaction scope for Sourcing."""

from datetime import datetime
from typing import Literal

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemSeen
from persistence.ports import StoredReplies, WaitingWork
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.stored import rechecked
from sourcing.adapters.tables import SHARED, EvidenceRow, ItemRow, ReadRow, SightingRow
from sourcing.domain.items import Evidence, PageSaid, SourceTitle, revision_of
from sourcing.ports import ReadFailed, ReadSucceeded, StoredItem

_LINK: TypeAdapter[CheckedLink] = TypeAdapter(CheckedLink)
"""A link read back is checked again, as every stored checked value is."""


class SqlReadRepository:
    """Satisfies ``sourcing.ports.ReadRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def status(self, read_id: ReadId) -> Literal["new", "held"]:
        held = await self._session.scalar(select(ReadRow.read_id).where(ReadRow.read_id == read_id))
        return "new" if held is None else "held"

    async def record(
        self, read_id: ReadId, source_id: SourceId, outcome: ReadSucceeded | ReadFailed
    ) -> Literal["recorded", "held"]:
        match outcome:
            case ReadSucceeded(accepted=accepted, refused=refused):
                result: dict[str, object] = {"outcome": "ok", "accepted": accepted, "refused": dict(refused)}
            case ReadFailed(error=error):
                result = {"outcome": error.kind, "accepted": 0, "refused": {}}
        recorded = await self._session.scalar(
            insert(ReadRow)
            .values(read_id=read_id, source_id=source_id, **result)
            .on_conflict_do_nothing(index_elements=[ReadRow.read_id])
            .returning(ReadRow.read_id)
        )
        return "held" if recorded is None else "recorded"


class SqlItemRepository:
    """Satisfies ``sourcing.ports.ItemRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(self, item_id: ItemId) -> StoredItem | None:
        held = (
            await self._session.execute(
                select(ItemRow.link, ItemRow.source_id, ItemRow.publisher, EvidenceRow.revision)
                .outerjoin(EvidenceRow, EvidenceRow.item_id == ItemRow.item_id)
                .where(ItemRow.item_id == item_id)
            )
        ).one_or_none()
        if held is None:
            return None
        link, source_id, publisher, revision = held
        return rechecked(
            f"item {item_id}",
            lambda: StoredItem(
                item_id=item_id,
                link=_LINK.validate_python(link),
                source_id=SourceId(source_id),
                publisher=Host(publisher),
                evidence_revision=revision,
            ),
        )

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
        created = await self._session.scalar(
            insert(ItemRow)
            .values(
                item_id=sighting.item_id,
                link=sighting.link,
                source_id=sighting.source_id,
                publisher=sighting.publisher,
            )
            # No target: the id is a hash of the link, and whichever of the two unique keys another read's insert
            # reaches first, the item is the same one.
            .on_conflict_do_nothing()
            .returning(ItemRow.item_id)
        )
        added = await self._session.scalar(
            insert(SightingRow)
            .values(
                item_id=sighting.item_id,
                read_id=sighting.read_id,
                source_id=sighting.source_id,
                title=sighting.title.untrusted_str(),
                excerpt=None if sighting.excerpt is None else sighting.excerpt.untrusted_str(),
                sighted_at=sighting.sighted_at,
                published_at=sighting.published_at,
            )
            .on_conflict_do_nothing(index_elements=[SightingRow.item_id, SightingRow.read_id])
            .returning(SightingRow.item_id)
        )
        if added is None:
            return "held"
        return "again" if created is None else "first"

    async def save_evidence(self, item_id: ItemId, page: PageSaid, *, fetched_at: datetime) -> Evidence | None:
        row = await self._session.get(EvidenceRow, item_id)
        new = revision_of(page, await self._called(item_id), None if row is None else _evidence(row))
        if new is None:
            return None
        if row is None:
            row = EvidenceRow(item_id=item_id)
            self._session.add(row)
        row.revision = new.revision
        row.title = new.page.title.untrusted_str()
        row.text = new.page.text.untrusted_str()
        row.readable = new.page.readable
        row.source_title = new.source_title.untrusted_str()
        row.source_title_since = new.source_title_since
        row.source_titles = {source_id: title.untrusted_str() for source_id, title in new.source_titles.items()}
        row.fetched_at = fetched_at
        await self._session.flush()
        return new

    async def _called(self, item_id: ItemId) -> list[SourceTitle]:
        """By the time of the sighting, and of one moment by the read, whose id ends in its time."""
        row, when = SightingRow, (SightingRow.sighted_at, SightingRow.read_id)
        of_item = select(row.source_id, row.title, *when).where(row.item_id == item_id).ext(distinct_on(row.source_id))
        newest = (
            await self._session.execute(of_item.order_by(row.source_id, *(column.desc() for column in when)))
        ).all()
        oldest = (await self._session.execute(of_item.order_by(row.source_id, *when))).all()
        first = {source_id: title for source_id, title, *_ in oldest}
        return [
            SourceTitle(SourceId(source_id), first=UntrustedText(first[source_id]), now=UntrustedText(title))
            for source_id, title, *_ in sorted(newest, key=lambda seen: (seen.sighted_at, seen.read_id), reverse=True)
        ]


def _evidence(row: EvidenceRow) -> Evidence:
    return Evidence(
        revision=row.revision,
        page=PageSaid(UntrustedText(row.title), UntrustedText(row.text), row.readable),
        source_title=UntrustedText(row.source_title),
        source_title_since=row.source_title_since,
        source_titles={SourceId(source_id): UntrustedText(title) for source_id, title in row.source_titles.items()},
    )


class SqlSourcingScope:
    """Satisfies ``sourcing.ports.SourcingScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._reads = SqlReadRepository(session)
        self._items = SqlItemRepository(session)
        self._waiting = SqlWaitingWork(session, SHARED, max_attempts=waiting_max_attempts)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def reads(self) -> SqlReadRepository:
        return self._reads

    @property
    def items(self) -> SqlItemRepository:
        return self._items

    @property
    def waiting(self) -> WaitingWork:
        return self._waiting
