"""SQLAlchemy repositories and the transaction scope for Sourcing."""

from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from typing import Final, Literal

from prometheus_client import Counter
from pydantic import TypeAdapter
from sqlalchemy import event, exists, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemSeen, SourceTitle
from contracts.internal.fetch import PreviewRefusal
from persistence.ports import Outbox, StoredReplies, WaitingWork
from persistence.sqlalchemy.repositories import SqlOutbox, SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.stored import rechecked
from sourcing.adapters.tables import OUTBOX, SHARED, EvidenceRow, ItemRow, ReadRow, SightingRow
from sourcing.domain.items import Called, Evidence, PageSaid, checked_picture, revision_of
from sourcing.domain.sources import next_read_of
from sourcing.ports import HeldArticle, ReadFailed, ReadSucceeded, StoredItem

_LINK: TypeAdapter[CheckedLink] = TypeAdapter(CheckedLink)
"""A link read back is checked again, as every stored checked value is."""
_READS: Final = Counter("sourcing_reads", "Reads recorded, by source and by ok or why it failed", ["source", "outcome"])
_REFUSED: Final = Counter("sourcing_entries_refused", "Entries that became no item", ["source", "reason"])
_TITLES: TypeAdapter[tuple[SourceTitle, ...]] = TypeAdapter(tuple[SourceTitle, ...])
_REFUSALS: TypeAdapter[tuple[PreviewRefusal, ...]] = TypeAdapter(tuple[PreviewRefusal, ...])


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
        if recorded is None:
            return "held"
        _once_committed(self._session, lambda: _count(source_id, outcome))
        return "recorded"


def _once_committed(session: AsyncSession, count: Callable[[], None]) -> None:
    """A read whose transaction is undone comes again, and is counted then."""
    event.listen(session.sync_session, "after_commit", lambda _: count(), once=True)


def _count(source_id: SourceId, outcome: ReadSucceeded | ReadFailed) -> None:
    match outcome:
        case ReadSucceeded(refused=refused):
            _READS.labels(source_id, "ok").inc()
            for reason, entries in refused.items():
                _REFUSED.labels(source_id, reason).inc(entries)
        case ReadFailed(error=error):
            _READS.labels(source_id, error.kind).inc()


class SqlItemRepository:
    """Satisfies ``sourcing.ports.ItemRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(self, item_id: ItemId) -> StoredItem | None:
        held = (
            await self._session.execute(
                select(ItemRow.link, ItemRow.source_id, ItemRow.publisher).where(ItemRow.item_id == item_id)
            )
        ).one_or_none()
        if held is None:
            return None
        link, source_id, publisher = held
        return rechecked(
            f"item {item_id}",
            lambda: StoredItem(
                item_id=item_id,
                link=_LINK.validate_python(link),
                source_id=SourceId(source_id),
                publisher=Host(publisher),
            ),
        )

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "returned", "again", "held"]:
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
        if created is not None:
            return "first"
        return "returned" if await self._renamed(sighting) or not await self._shown_before(sighting) else "again"

    async def _renamed(self, sighting: ItemSeen) -> bool:
        """Whether this source gave it another title last time."""
        title = sighting.title.untrusted_str()
        last = await self._session.scalar(
            select(SightingRow.title)
            .where(
                SightingRow.item_id == sighting.item_id,
                SightingRow.source_id == sighting.source_id,
                SightingRow.read_id < sighting.read_id,
            )
            .order_by(SightingRow.title == "", SightingRow.read_id.desc())
            .limit(1)
        )
        return title != "" and last is not None and last != title

    async def _shown_before(self, sighting: ItemSeen) -> bool:
        """Whether any source's last good read before this one held it: it did when none came after the source's
        sighting."""
        shown, later = aliased(SightingRow), aliased(ReadRow)
        none_after = ~exists().where(
            later.source_id == shown.source_id,
            later.outcome == "ok",
            later.read_id > shown.read_id,
            or_(later.source_id != sighting.source_id, later.read_id < sighting.read_id),
        )
        held = select(shown.read_id).where(
            shown.item_id == sighting.item_id,
            or_(shown.source_id != sighting.source_id, shown.read_id < sighting.read_id),
            none_after,
        )
        return await self._session.scalar(held.limit(1)) is not None

    async def take_over(self, item_id: ItemId, source_id: SourceId) -> None:
        await self._session.execute(update(ItemRow).where(ItemRow.item_id == item_id).values(source_id=source_id))
        waiting = SHARED.waiting_work
        await self._session.execute(
            update(waiting).where(waiting.c.subject == item_id).values(trigger=next_read_of(source_id))
        )

    async def save_evidence(self, item_id: ItemId, page: PageSaid) -> Evidence | None:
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
        row.image = new.page.image
        row.refuses = list(new.page.refuses)
        row.title_since = new.title_since
        row.source_titles = _TITLES.dump_python(new.source_titles, mode="json")
        await self._session.flush()
        return new

    async def held_articles(self, *, since: datetime, after: ItemId | None, limit: int) -> Sequence[HeldArticle]:
        query = (
            select(EvidenceRow, ItemRow.link, ItemRow.source_id, ItemRow.publisher)
            .join(ItemRow, ItemRow.item_id == EvidenceRow.item_id)
            .where(EvidenceRow.updated_at >= since)
            .order_by(EvidenceRow.item_id)
            .limit(limit)
        )
        if after is not None:
            query = query.where(EvidenceRow.item_id > after)
        held: list[HeldArticle] = []
        for row, link, source_id, publisher in (await self._session.execute(query)).all():
            item = rechecked(f"item {row.item_id}", partial(_stored, row.item_id, link, source_id, publisher))
            if item is not None:
                held.append(HeldArticle(item=item, evidence=_evidence(row), saved_at=row.updated_at))
        return held

    async def _called(self, item_id: ItemId) -> list[Called]:
        """A source's titles in the order of its reads, not of their answers: a slow read can be applied after the one
        that followed it. Only where it never gave a title is it the empty one."""
        row = SightingRow
        none, read = row.title == "", row.read_id
        of_item = select(row.source_id, row.title, row.sighted_at).where(row.item_id == item_id)
        of_source = of_item.ext(distinct_on(row.source_id)).order_by(row.source_id, none)
        last = (await self._session.execute(of_source.order_by(read.desc()))).all()
        first = {source_id: title for source_id, title, _ in await self._session.execute(of_source.order_by(read))}
        return [
            Called(SourceId(source_id), first=UntrustedText(first[source_id]), now=UntrustedText(title))
            for source_id, title, _ in sorted(last, key=lambda seen: (seen.sighted_at, seen.source_id), reverse=True)
        ]


def _stored(item_id: str, link: str, source_id: str, publisher: str) -> StoredItem:
    return StoredItem(
        item_id=ItemId(item_id),
        link=_LINK.validate_python(link),
        source_id=SourceId(source_id),
        publisher=Host(publisher),
    )


def _evidence(row: EvidenceRow) -> Evidence:
    return Evidence(
        revision=row.revision,
        page=PageSaid(
            UntrustedText(row.title),
            UntrustedText(row.text),
            row.readable,
            image=checked_picture(row.image),
            refuses=_REFUSALS.validate_python(row.refuses),
        ),
        title_since=row.title_since,
        source_titles=_TITLES.validate_python(row.source_titles),
    )


class SqlSourcingScope:
    """Satisfies ``sourcing.ports.SourcingScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._reads = SqlReadRepository(session)
        self._items = SqlItemRepository(session)
        self._waiting = SqlWaitingWork(session, SHARED, max_attempts=waiting_max_attempts)
        self._outbox = SqlOutbox(session, OUTBOX)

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

    @property
    def outbox(self) -> Outbox:
        return self._outbox
