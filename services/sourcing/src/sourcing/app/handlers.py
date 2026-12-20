"""Sourcing's event handlers (``events.handler.EventHandler``)."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, final

from contracts.ids import ItemId
from contracts.internal.events import ArticleTarget, FetchDue, ItemEvidence, ItemSeen, ReadDue, ReadmeTarget, Tick
from contracts.internal.fetch import (
    ArticleRequest,
    EntriesResult,
    FetchError,
    FetchResult,
    PageResult,
    ReadmeRequest,
)
from contracts.protocol import Envelope, EventPayload
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.clock import Clock
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result
from sourcing.domain.articles import rendered_of
from sourcing.domain.items import NO_PAGE, AcceptedEntry, PageSaid, evidence_target, plan_sightings
from sourcing.domain.sources import SourceConfig, fetch_of, next_read_of, period_of, read_id_of
from sourcing.ports import (
    FetcherPort,
    ReadFailed,
    ReadSucceeded,
    SourceList,
    SourcingScope,
    StoredItem,
)

_LOG: Final = logging.getLogger(__name__)


OUTBOX_BATCH: Final = 200
"""Owed events a tick sends at most (placeholder): a republish of thousands of articles goes out over minutes, so one
reply stays well inside the hop's call timeout and the broker's request size."""


class TickHandler:
    """No outside call: one ``ReadDue`` per source with no read recorded for its current period, then up to
    :data:`OUTBOX_BATCH` of the events the outbox holds, oldest first. The period is the clock's, not the tick's slot,
    so a backlog of ticks asks for one read and a missed tick skips none."""

    def __init__(self, sources: SourceList, emitter: Emitter, clock: Clock) -> None:
        self._sources = sources
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[Tick], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[Tick], prepared: None, scope: SourcingScope) -> Applied | Stale:
        now = self._clock.now()
        reads = [
            ReadDue(read_id=read_id_of(source.id, period_of(source, now)), source_id=source.id)
            for source in self._sources.all()
        ]
        due = [read for read in reads if await scope.reads.status(read.read_id) == "new"]
        owed = await scope.outbox.take(OUTBOX_BATCH)
        return Applied(emit=(*(self._emitter.emit(read, cause=event) for read in due), *owed))


@final
@dataclass(frozen=True, slots=True)
class ReadHeld:
    """Nothing to do: the read's natural key is already recorded, or its source has left the list."""


@final
@dataclass(frozen=True, slots=True)
class ReadFetched:
    outcome: Result[FetchResult, FetchError]


class ReadDueHandler:
    """``prepare``: skip a held read, else fetch the source's feed or list page. ``apply``: record the read, add a
    sighting per accepted entry (``ItemSeen`` unless ``held``), ``FetchDue`` per ``first`` and ``returned``, and the
    source's resumed waiting work as ``FetchDue`` (trigger ``next_read_of``), whether or not this read's own fetch
    succeeded. A known item whose source has left the list is this one's from now on, its waiting work included."""

    def __init__(
        self,
        sources: SourceList,
        fetcher: FetcherPort,
        units: UnitOfWork[SourcingScope],
        emitter: Emitter,
        clock: Clock,
    ) -> None:
        self._sources = sources
        self._fetcher = fetcher
        self._units = units
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[ReadDue], attempt: int) -> ReadHeld | ReadFetched:
        read = event.data
        source = self._sources.get(read.source_id)
        if source is None:
            return ReadHeld()
        actor = Actor("sourcing", EventCause(event.id))
        if await self._units.run(actor, lambda scope: scope.reads.status(read.read_id)) == "held":
            return ReadHeld()
        return ReadFetched(await self._fetcher.fetch(fetch_of(source)))

    async def apply(
        self, event: Envelope[ReadDue], prepared: ReadHeld | ReadFetched, scope: SourcingScope
    ) -> Applied | Stale:
        source = self._sources.get(event.data.source_id)
        if isinstance(prepared, ReadHeld) or source is None:
            return Applied(emit=())
        read = event.data
        accepted: tuple[AcceptedEntry, ...] = ()
        outcome: ReadSucceeded | ReadFailed
        match prepared.outcome:
            case Ok(value=EntriesResult(entries=entries, final_url=read_from)):
                plan = plan_sightings(source, entries, read_from=read_from, now=self._clock.now())
                accepted = plan.accepted
                outcome = ReadSucceeded(accepted=len(accepted), refused=plan.refused)
            case Ok():
                raise Unavailable("fetcher")  # a page where entries were asked for: the Fetcher itself failed
            case Err(error=error):
                outcome = ReadFailed(error)
        if await scope.reads.record(read.read_id, source.id, outcome) == "held":
            return Applied(emit=())
        if isinstance(outcome, ReadFailed):
            _LOG.warning("a read of the source %s failed: %s", source.id, outcome.error.kind)
        seen, fetches = await self._sight(read, source, accepted, scope)
        asked = {fetch.item_id for fetch in fetches}
        resumed = [fetch for fetch in await self._resume(source, scope) if fetch.item_id not in asked]
        payloads: list[EventPayload] = [*seen, *fetches, *resumed]
        return Applied(emit=tuple(self._emitter.emit(payload, cause=event) for payload in payloads))

    async def _sight(
        self, read: ReadDue, source: SourceConfig, accepted: Sequence[AcceptedEntry], scope: SourcingScope
    ) -> tuple[list[ItemSeen], list[FetchDue]]:
        """Every sighting, and the fetch of each item never seen before or back again, in page order. They are stored in
        the order of their ids: two reads with the same new items in another order would each wait for the other."""
        seen: dict[ItemId, ItemSeen] = {}
        fetches: dict[ItemId, FetchDue] = {}
        for entry in sorted(accepted, key=lambda entry: entry.item_id):
            sighting = ItemSeen(
                item_id=entry.item_id,
                read_id=read.read_id,
                link=entry.link,
                source_id=source.id,
                publisher=entry.publisher,
                title=entry.title,
                excerpt=entry.excerpt,
                sighted_at=self._clock.now(),
                published_at=entry.published_at,
            )
            held = await scope.items.add_sighting(sighting)
            if held == "held":
                continue
            seen[entry.item_id] = sighting
            if held != "first":
                await self._take_over(entry, source, scope)
            if held != "again":
                fetches[entry.item_id] = FetchDue(item_id=entry.item_id, what=evidence_target(entry.link))
        in_page_order = [entry.item_id for entry in accepted]
        return [seen[each] for each in in_page_order if each in seen], [
            fetches[each] for each in in_page_order if each in fetches
        ]

    async def _take_over(self, entry: AcceptedEntry, source: SourceConfig, scope: SourcingScope) -> None:
        item = await scope.items.find(entry.item_id)
        if item is not None and self._sources.get(item.source_id) is None:
            await scope.items.take_over(item.item_id, source.id)

    async def _resume(self, source: SourceConfig, scope: SourcingScope) -> list[FetchDue]:
        """A fetch for each of the source's items whose last one failed. One whose record cannot be used any more stays
        parked: each read counts an attempt, so it ends lost and counted, not forgotten."""
        fetches: list[FetchDue] = []
        for parked in await scope.waiting.due(next_read_of(source.id)):
            item = await scope.items.find(ItemId(parked.subject))
            if item is not None:
                fetches.append(FetchDue(item_id=item.item_id, what=evidence_target(item.link)))
        return fetches


class FetchDueHandler:
    """``prepare``: fetch the article or README. ``apply``: save the evidence (``ItemEvidence`` and the raw layer's
    ``ArticleRendered`` when it is a new revision), so an item has a story whatever its address answers. A
    ``FetchError`` is saved as :data:`NO_PAGE`, and the fetch is parked (trigger ``next_read_of`` the item's source);
    else its waiting work is ``done``."""

    def __init__(self, fetcher: FetcherPort, emitter: Emitter, clock: Clock) -> None:
        self._fetcher = fetcher
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[FetchDue], attempt: int) -> Result[FetchResult, FetchError]:
        match event.data.what:
            case ArticleTarget(url=url):
                return await self._fetcher.fetch(ArticleRequest(url=url))
            case ReadmeTarget(repo=repo):
                return await self._fetcher.fetch(ReadmeRequest(repo=repo))

    async def apply(
        self, event: Envelope[FetchDue], prepared: Result[FetchResult, FetchError], scope: SourcingScope
    ) -> Applied | Stale:
        item = await scope.items.find(event.data.item_id)
        if item is None:
            # The database was restored to a time before the item (the next read brings it back), or its link no longer
            # passes its check.
            _LOG.warning("fetched an item this database cannot use: %s", event.data.item_id)
            return Applied(emit=())
        match prepared:
            case Ok(value=PageResult() as page):
                await scope.waiting.done(item.item_id)
                return await self._save(event, item, PageSaid.of(page), page, scope)
            case Ok():
                raise Unavailable("fetcher")  # entries where a page was asked for: the Fetcher itself failed
            case Err(error=error):
                await scope.waiting.park(item.item_id, error.kind, next_read_of(item.source_id))
                return await self._save(event, item, NO_PAGE, None, scope)

    async def _save(
        self, event: Envelope[FetchDue], item: StoredItem, said: PageSaid, page: PageResult | None, scope: SourcingScope
    ) -> Applied:
        saved = await scope.items.save_evidence(event.data.item_id, said)
        if saved is None:
            return Applied(emit=())
        evidence = ItemEvidence(
            item_id=event.data.item_id,
            revision=saved.revision,
            source_titles=saved.source_titles,
            title=saved.page.title,
            title_since=saved.title_since,
            text=saved.page.text,
            readable=saved.page.readable,
            image=saved.page.image,
            refuses=saved.page.refuses,
        )
        article = rendered_of(
            item_id=item.item_id,
            link=item.link,
            publisher=item.publisher,
            saved=saved,
            page=page,
            read_at=self._clock.now(),
        )
        return Applied(emit=(self._emitter.emit(evidence, cause=event), self._emitter.emit(article, cause=event)))
