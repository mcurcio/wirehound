"""Digest desk's event handlers. ``ArticleRendered`` only stores the item's newest revision and asks no model, so
articles are taken in at any rate and at no cost; ``Tick`` takes the steps due (``domain.article.steps``: state a
chunk, then verify it), the earliest read article first. So what the models are paid for is bounded by the ticks, and
stopping the ticks' hop stops the spending while articles are still taken in. The revision's ``ArticleDigest`` is told
once every chunk of it is verified: by a tick, or by its own event when no step is left (a withheld article, or one
whose every chunk was verified before).

Each step is one model call, and a tick takes at most :data:`TICK_STEPS`, and at most one per chunk, so it stays well
inside the hop's call timeout; an article is digested over several ticks, each step's result kept, so a retry repeats
only the step whose call failed.

``Tick``'s ``prepare`` reads in its own short transaction and calls the models with no transaction open; ``apply``
reads again, and leaves an article that moved meanwhile, or whose chunks did, for the next tick."""

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, final

from contracts.internal.events import ArticleRendered, Tick
from contracts.protocol import Envelope, EventPayload, OutgoingEvent
from contracts.published import Fact
from digest_desk.app.digesting import Digesting
from digest_desk.domain.article import HeldArticle, Makers, State, Step, StoredChunk, Verify, progressed, steps, taken
from digest_desk.ports import DigestDeskScope
from events.emitter import Emitter
from events.handler import Applied, Stale
from models.port import ModelError
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.clock import Clock
from primitives.result import Err, Ok

_LOG: Final = logging.getLogger(__name__)

TICK_STEPS: Final = 2
"""Steps one tick takes at most, over every due article (placeholder)."""
TICK_ARTICLES: Final = 16
"""Due articles one tick reads at most."""
START_WITHIN_SECONDS: Final = 5.0
"""A tick starts another step only this soon after its first (placeholder): each step is one call, bounded by the
model timeout, so the tick then ends inside the hop's call timeout."""

_SERVICE: Final = "digest-desk"


@final
@dataclass(frozen=True, slots=True)
class _Read:
    held: HeldArticle | None
    stored: Mapping[str, StoredChunk]


@final
@dataclass(frozen=True, slots=True)
class _Work:
    stated: Mapping[str, tuple[Fact, ...]]
    verified: Mapping[str, tuple[Fact, ...]]
    failure: ModelError | None

    @property
    def calls(self) -> int:
        return len(self.stated) + len(self.verified) + (self.failure is not None)


_NOTHING: Final = _Work({}, {}, None)


async def _read(scope: DigestDeskScope, held: HeldArticle | None) -> _Read:
    return _Read(held, {} if held is None else dict(await scope.chunks.of(held.item_id)))


async def _digest(digesting: Digesting, due: Sequence[Step], held: HeldArticle, started: float) -> _Work:
    """Each step in turn, up to the first call that fails, starting none past :data:`START_WITHIN_SECONDS` after
    ``started`` (``time.monotonic``)."""
    stated: dict[str, tuple[Fact, ...]] = {}
    verified: dict[str, tuple[Fact, ...]] = {}
    for step in due:
        if (stated or verified) and time.monotonic() - started > START_WITHIN_SECONDS:
            break
        match step:
            case State(chunk=chunk):
                done, into = await digesting.state(chunk, held.article), stated
            case Verify(chunk=chunk, facts=facts):
                done, into = await digesting.verify(chunk, facts, held.article), verified
        match done:
            case Ok(value=facts):
                into[chunk.key] = facts
            case Err(error=error):
                return _Work(stated, verified, error)
    return _Work(stated, verified, None)


async def _moved_on[C: EventPayload](
    held: HeldArticle,
    stored: Mapping[str, StoredChunk],
    work: _Work,
    *,
    makers: Makers,
    scope: DigestDeskScope,
    emitter: Emitter,
    cause: Envelope[C],
) -> tuple[OutgoingEvent, ...]:
    progress = progressed(held, stored, stated=work.stated, verified=work.verified, failure=work.failure, makers=makers)
    await scope.articles.save(progress.held)
    await scope.chunks.keep(held.item_id, progress.chunks)
    if work.failure is not None:
        _LOG.info("item %s revision %d: a model call failed (%s)", held.item_id, held.revision, work.failure)
    if progress.held.parked and not held.parked:
        _LOG.warning(
            "item %s revision %d: parked after %d failed model calls",
            held.item_id,
            held.revision,
            progress.held.attempts,
        )
    return () if progress.told is None else (emitter.emit(progress.told, cause=cause),)


class ArticleRenderedHandler:
    def __init__(self, makers: Makers, emitter: Emitter) -> None:
        """``makers``: whose chunks count as digested already."""
        self._makers = makers
        self._emitter = emitter

    async def prepare(self, event: Envelope[ArticleRendered], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[ArticleRendered], prepared: None, scope: DigestDeskScope) -> Applied | Stale:
        now = await _read(scope, await scope.articles.get_to_change(event.data.item_id))
        if now.held is not None and event.data.revision <= now.held.revision:
            return Applied(emit=())
        told = await _moved_on(
            taken(event.data, now.held),
            now.stored,
            _NOTHING,
            makers=self._makers,
            scope=scope,
            emitter=self._emitter,
            cause=event,
        )
        return Applied(emit=told)


@final
@dataclass(frozen=True, slots=True)
class TickPlan:
    articles: tuple[tuple[_Read, _Work], ...]
    """Each due article as read (``held`` set), and the steps taken of it."""


class TickHandler:
    """Takes up to :data:`TICK_STEPS` steps of the due articles, the earliest read first. A rate limit or an endpoint
    that answers nobody stops the tick: the next one tries again. A tick older than ``oldest_tick`` does nothing: after
    a pause the ticks missed would all be worked through at once."""

    def __init__(
        self,
        digesting: Digesting,
        units: UnitOfWork[DigestDeskScope],
        emitter: Emitter,
        clock: Clock,
        *,
        oldest_tick: timedelta,
    ) -> None:
        self._digesting = digesting
        self._units = units
        self._emitter = emitter
        self._clock = clock
        self._oldest_tick = oldest_tick

    async def prepare(self, event: Envelope[Tick], attempt: int) -> TickPlan:
        if self._clock.now() - event.data.slot > self._oldest_tick:
            return TickPlan(())

        async def read(scope: DigestDeskScope) -> tuple[_Read, ...]:
            return tuple([await _read(scope, held) for held in await scope.articles.due(TICK_ARTICLES)])

        due = await self._units.run(Actor(_SERVICE, EventCause(event.id)), read)
        planned: list[tuple[_Read, _Work]] = []
        budget, started = TICK_STEPS, time.monotonic()
        for each in due:
            held = each.held
            assert held is not None  # noqa: S101 - due articles are held
            left = steps(held.article, each.stored, self._digesting.makers)
            if not left:  # every chunk verified: tell its digest now
                planned.append((each, _NOTHING))
                continue
            if budget == 0 or (budget < TICK_STEPS and time.monotonic() - started > START_WITHIN_SECONDS):
                continue
            work = await _digest(self._digesting, left[:budget], held, started)
            planned.append((each, work))
            budget -= work.calls
            if work.failure == "unavailable":
                break
        return TickPlan(tuple(planned))

    async def apply(self, event: Envelope[Tick], prepared: TickPlan, scope: DigestDeskScope) -> Applied | Stale:
        told: list[OutgoingEvent] = []
        for read, work in prepared.articles:
            held = read.held
            assert held is not None  # noqa: S101 - due articles are held
            if await _read(scope, await scope.articles.get_to_change(held.item_id)) != read:
                continue  # its own event brought a newer revision meanwhile
            told += await _moved_on(
                held,
                read.stored,
                work,
                makers=self._digesting.makers,
                scope=scope,
                emitter=self._emitter,
                cause=event,
            )
        return Applied(emit=tuple(told))
