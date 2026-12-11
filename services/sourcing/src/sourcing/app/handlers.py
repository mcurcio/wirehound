"""Sourcing's event handlers (``events.handler.EventHandler``)."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, final

from checked_line.untrusted import UntrustedText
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
from sourcing.domain.items import (
    MAX_TEXT_BYTES,
    MAX_TITLE_BYTES,
    AcceptedEntry,
    evidence_target,
    kept_text,
    plan_sightings,
)
from sourcing.domain.sources import SourceConfig, fetch_of, next_read_of, read_id_of
from sourcing.ports import (
    EvidenceChanged,
    EvidenceSame,
    FetcherPort,
    ReadFailed,
    ReadSucceeded,
    SourceList,
    SourcingScope,
)

_LOG: Final = logging.getLogger(__name__)


class TickHandler:
    """No outside call: one ``ReadDue`` per source due at the tick's slot."""

    def __init__(self, sources: SourceList, emitter: Emitter) -> None:
        self._sources = sources
        self._emitter = emitter

    async def prepare(self, event: Envelope[Tick], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[Tick], prepared: None, scope: SourcingScope) -> Applied | Stale:
        slot = event.data.slot
        due = [ReadDue(read_id=read_id_of(source.id, slot), source_id=source.id) for source in self._sources.due(slot)]
        return Applied(emit=tuple(self._emitter.emit(read, cause=event) for read in due))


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
    sighting per accepted entry (``ItemSeen`` unless ``held``), ``FetchDue`` per ``first``, and the source's resumed
    waiting work as ``FetchDue`` (trigger ``next_read_of``), whether or not this read's own fetch succeeded."""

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
            case Ok(value=EntriesResult(entries=entries)):
                plan = plan_sightings(source, entries)
                accepted = plan.accepted
                outcome = ReadSucceeded(accepted=len(accepted), refused=plan.refused)
            case Ok():
                raise Unavailable("fetcher")  # a page where entries were asked for: the Fetcher itself failed
            case Err(error=error):
                outcome = ReadFailed(error)
        if await scope.reads.record(read.read_id, source.id, outcome) == "held":
            return Applied(emit=())
        payloads = [
            *await self._sight(read, source, accepted, scope),
            *await self._resume(source, scope),
        ]
        return Applied(emit=tuple(self._emitter.emit(payload, cause=event) for payload in payloads))

    async def _sight(
        self, read: ReadDue, source: SourceConfig, accepted: Sequence[AcceptedEntry], scope: SourcingScope
    ) -> list[EventPayload]:
        """Every sighting in page order, then the first fetch of each item never seen before."""
        seen: list[EventPayload] = []
        fetches: list[EventPayload] = []
        for entry in accepted:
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
            if held != "held":
                seen.append(sighting)
            if held == "first":
                fetches.append(FetchDue(item_id=entry.item_id, what=evidence_target(source, entry.link)))
        return seen + fetches

    async def _resume(self, source: SourceConfig, scope: SourcingScope) -> list[EventPayload]:
        """A fetch for each of the source's items whose last one failed. One whose record cannot be used any more stays
        parked: each read counts an attempt, so it ends lost and counted, not forgotten."""
        fetches: list[EventPayload] = []
        for parked in await scope.waiting.due(next_read_of(source.id)):
            item = await scope.items.find(ItemId(parked.subject))
            if item is not None:
                fetches.append(FetchDue(item_id=item.item_id, what=evidence_target(source, item.link)))
        return fetches


class FetchDueHandler:
    """``prepare``: fetch the article or README. ``apply``: save the evidence (``ItemEvidence`` when changed,
    waiting work ``done``), or park it (trigger ``next_read_of`` the item's source) on a ``FetchError``."""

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
                return await self._keep(event, page, scope)
            case Ok():
                raise Unavailable("fetcher")  # entries where a page was asked for: the Fetcher itself failed
            case Err(error=error):
                await scope.waiting.park(item.item_id, error.kind, next_read_of(item.source_id))
                return Applied(emit=())

    async def _keep(self, event: Envelope[FetchDue], page: PageResult, scope: SourcingScope) -> Applied:
        item_id, fetched_at = event.data.item_id, self._clock.now()
        title = kept_text(page.title, max_bytes=MAX_TITLE_BYTES)
        text = kept_text(page.text, max_bytes=MAX_TEXT_BYTES) if page.readable else UntrustedText("")
        saved = await scope.items.save_evidence(
            item_id, title=title, text=text, readable=page.readable, fetched_at=fetched_at
        )
        await scope.waiting.done(item_id)
        match saved:
            case EvidenceSame():
                return Applied(emit=())
            case EvidenceChanged(revision=revision):
                evidence = ItemEvidence(
                    item_id=item_id,
                    revision=revision,
                    title=title,
                    text=text,
                    readable=page.readable,
                    fetched_at=fetched_at,
                )
                return Applied(emit=(self._emitter.emit(evidence, cause=event),))
