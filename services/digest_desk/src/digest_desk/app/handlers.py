"""Digest desk's event handlers. ``ArticleRendered`` holds the item's newest revision and digests its first chunks
still to digest; ``Tick`` digests the chunks still due, the earliest read article first. Either tells the revision's
``ArticleDigest`` once no chunk of it waits. A withheld article is told at once, with no model call.

Each reply makes at most a few model calls (:data:`EVENT_CHUNKS`, :data:`TICK_CHUNKS`), so it stays well inside the
hop's call timeout; a long article is digested over several ticks, its progress kept chunk by chunk.

``prepare`` reads in its own short transaction and calls the models with no transaction open; ``apply`` reads again,
and when the article or its chunks moved meanwhile answers ``Stale`` (``ArticleRendered``) or leaves that article for
the next tick (``Tick``)."""

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, final

from contracts.internal.events import ArticleRendered, Tick
from contracts.protocol import Envelope, EventPayload, OutgoingEvent
from contracts.published import Fact
from digest_desk.app.digesting import Digesting
from digest_desk.domain.article import HeldArticle, StoredChunk, pending, progressed, taken, withheld
from digest_desk.domain.chunks import Chunk
from digest_desk.ports import DigestDeskScope
from events.emitter import Emitter
from events.handler import Applied, Stale
from models.port import ModelError
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.result import Err, Ok

_LOG: Final = logging.getLogger(__name__)

EVENT_CHUNKS: Final = 2
"""Chunks an ``ArticleRendered`` reply digests at most (placeholder); a tick takes the rest."""
TICK_CHUNKS: Final = 2
"""Chunks one tick digests at most, over every due article (placeholder)."""
TICK_ARTICLES: Final = 16
"""Due articles one tick reads at most."""
START_WITHIN_SECONDS: Final = 5.0
"""A reply starts another chunk only this soon after its first (placeholder): with two calls per chunk, each bounded by
the model timeout, the reply then ends inside the hop's call timeout."""

_SERVICE: Final = "digest-desk"


@final
@dataclass(frozen=True, slots=True)
class _Read:
    held: HeldArticle | None
    stored: Mapping[str, StoredChunk]


@final
@dataclass(frozen=True, slots=True)
class _Work:
    digested: Mapping[str, tuple[Fact, ...]]
    failure: ModelError | None


async def _read(scope: DigestDeskScope, held: HeldArticle | None) -> _Read:
    return _Read(held, {} if held is None else dict(await scope.chunks.of(held.item_id)))


async def _digest(digesting: Digesting, chunks: Sequence[Chunk], held: HeldArticle, started: float) -> _Work:
    """Each chunk in turn, up to the first call that fails, starting none past :data:`START_WITHIN_SECONDS` after
    ``started`` (``time.monotonic``)."""
    digested: dict[str, tuple[Fact, ...]] = {}
    for chunk in chunks:
        if digested and time.monotonic() - started > START_WITHIN_SECONDS:
            break
        match await digesting.digest(chunk, held.article):
            case Ok(value=facts):
                digested[chunk.key] = facts
            case Err(error=error):
                return _Work(digested, error)
    return _Work(digested, None)


async def _moved_on[C: EventPayload](
    held: HeldArticle,
    stored: Mapping[str, StoredChunk],
    work: _Work,
    *,
    digesting: Digesting,
    scope: DigestDeskScope,
    emitter: Emitter,
    cause: Envelope[C],
) -> tuple[OutgoingEvent, ...]:
    progress = progressed(held, stored, work.digested, failure=work.failure, made_by=digesting.made_by)
    await scope.articles.save(progress.held)
    await scope.chunks.keep(held.item_id, progress.chunks)
    if work.failure is not None:
        _LOG.info("item %s revision %d: a digest call failed (%s)", held.item_id, held.revision, work.failure)
    if progress.held.parked and not held.parked:
        _LOG.warning(
            "item %s revision %d: parked after %d failed digest calls",
            held.item_id,
            held.revision,
            progress.held.attempts,
        )
    return () if progress.told is None else (emitter.emit(progress.told, cause=cause),)


@final
@dataclass(frozen=True, slots=True)
class ArticlePlan:
    read: _Read
    held: HeldArticle | None
    """The revision as it will be held; ``None``: an older revision, nothing to do."""
    work: _Work


class ArticleRenderedHandler:
    def __init__(self, digesting: Digesting, units: UnitOfWork[DigestDeskScope], emitter: Emitter) -> None:
        self._digesting = digesting
        self._units = units
        self._emitter = emitter

    async def prepare(self, event: Envelope[ArticleRendered], attempt: int) -> ArticlePlan:
        article = event.data

        async def read(scope: DigestDeskScope) -> _Read:
            return await _read(scope, await scope.articles.get(article.item_id))

        read_now = await self._units.run(Actor(_SERVICE, EventCause(event.id)), read)
        if read_now.held is not None and article.revision <= read_now.held.revision:
            return ArticlePlan(read_now, None, _Work({}, None))
        held = taken(article, read_now.held)
        stored = read_now.stored if read_now.held is not None else {}
        if withheld(article) is not None:
            return ArticlePlan(read_now, held, _Work({}, None))
        chunks = pending(article, stored, self._digesting.made_by)[:EVENT_CHUNKS]
        return ArticlePlan(read_now, held, await _digest(self._digesting, chunks, held, time.monotonic()))

    async def apply(
        self, event: Envelope[ArticleRendered], prepared: ArticlePlan, scope: DigestDeskScope
    ) -> Applied | Stale:
        now = await _read(scope, await scope.articles.get(event.data.item_id))
        if now != prepared.read:
            return Stale("the article or its chunks changed meanwhile")
        if prepared.held is None:
            return Applied(emit=())
        told = await _moved_on(
            prepared.held,
            now.stored,
            prepared.work,
            digesting=self._digesting,
            scope=scope,
            emitter=self._emitter,
            cause=event,
        )
        return Applied(emit=told)


@final
@dataclass(frozen=True, slots=True)
class TickPlan:
    articles: tuple[tuple[_Read, _Work], ...]
    """Each due article as read (``held`` set), and what was digested of it."""


class TickHandler:
    """Digests up to :data:`TICK_CHUNKS` chunks of the due articles, the earliest read first. A rate limit or an
    endpoint that answers nobody stops the tick: the next one tries again."""

    def __init__(self, digesting: Digesting, units: UnitOfWork[DigestDeskScope], emitter: Emitter) -> None:
        self._digesting = digesting
        self._units = units
        self._emitter = emitter

    async def prepare(self, event: Envelope[Tick], attempt: int) -> TickPlan:
        async def read(scope: DigestDeskScope) -> tuple[_Read, ...]:
            return tuple([await _read(scope, held) for held in await scope.articles.due(TICK_ARTICLES)])

        due = await self._units.run(Actor(_SERVICE, EventCause(event.id)), read)
        planned: list[tuple[_Read, _Work]] = []
        budget, started = TICK_CHUNKS, time.monotonic()
        for each in due:
            held = each.held
            assert held is not None  # noqa: S101 - due articles are held
            chunks = pending(held.article, each.stored, self._digesting.made_by)
            if not chunks:  # nothing left to digest: tell its digest now
                planned.append((each, _Work({}, None)))
                continue
            if budget == 0 or (budget < TICK_CHUNKS and time.monotonic() - started > START_WITHIN_SECONDS):
                continue
            work = await _digest(self._digesting, chunks[:budget], held, started)
            planned.append((each, work))
            budget -= len(work.digested) + (work.failure is not None)
            if work.failure == "unavailable":
                break
        return TickPlan(tuple(planned))

    async def apply(self, event: Envelope[Tick], prepared: TickPlan, scope: DigestDeskScope) -> Applied | Stale:
        told: list[OutgoingEvent] = []
        for read, work in prepared.articles:
            held = read.held
            assert held is not None  # noqa: S101 - due articles are held
            if await _read(scope, await scope.articles.get(held.item_id)) != read:
                continue  # its own event moved it on meanwhile
            told += await _moved_on(
                held,
                read.stored,
                work,
                digesting=self._digesting,
                scope=scope,
                emitter=self._emitter,
                cause=event,
            )
        return Applied(emit=tuple(told))
