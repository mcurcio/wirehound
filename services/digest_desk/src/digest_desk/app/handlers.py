"""Digest desk's event handlers. ``ArticleRendered`` only stores the item's newest revision and asks no model, so
articles are taken in at any rate and at no cost; ``Tick`` takes the steps due (``domain.article.steps``: state a
chunk, then verify it), the earliest read article first. So what the models are paid for is bounded by the ticks, and
stopping the ticks' hop stops the spending while articles are still taken in. The revision's ``ArticleDigest`` is told
once every chunk of it is verified: by a tick, or by its own event when no step is left (a withheld article, or one
whose every chunk was verified before).

Each step is one model call, and a tick takes at most :data:`TICK_STEPS`, and at most one per chunk, so it stays well
inside the hop's call timeout; an article is digested over several ticks, each step's result kept, so a retry repeats
only the step whose call failed.

``Tick``'s ``prepare`` calls the models with no transaction open, and keeps each answer in a short one of its own as
soon as it has it. ``apply`` then goes by what is kept: it counts a failed call, and tells a digest once it is
complete."""

import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, final

from contracts.internal.events import ArticleRendered, Tick
from contracts.protocol import Envelope, EventPayload, OutgoingEvent
from digest_desk.app.digesting import Digesting
from digest_desk.domain.article import HeldArticle, Makers, State, Step, Verify, progressed, steps, taken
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


async def _moved_on[C: EventPayload](
    held: HeldArticle,
    failure: ModelError | None,
    *,
    makers: Makers,
    scope: DigestDeskScope,
    emitter: Emitter,
    cause: Envelope[C],
) -> tuple[OutgoingEvent, ...]:
    """``held`` saved after ``failure``, with the chunks of its revision that are kept; its digest, once all are
    verified."""
    stored = await scope.chunks.of(held.item_id)
    progress = progressed(held, stored, stated={}, verified={}, failure=failure, makers=makers)
    await scope.articles.save(progress.held)
    await scope.chunks.keep(held.item_id, progress.chunks)
    if failure is not None:
        _LOG.info("item %s revision %d: a model call failed (%s)", held.item_id, held.revision, failure)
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
        now = await scope.articles.get_to_change(event.data.item_id)
        if now is not None and event.data.revision <= now.revision:
            return Applied(emit=())
        told = await _moved_on(
            taken(event.data, now),
            None,
            makers=self._makers,
            scope=scope,
            emitter=self._emitter,
            cause=event,
        )
        return Applied(emit=told)


@final
@dataclass(frozen=True, slots=True)
class TickPlan:
    articles: tuple[tuple[HeldArticle, ModelError | None], ...]
    """Each article worked on, as it was read, and why its last call failed. What its other calls answered is kept
    already."""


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
        if event.data.is_older_than(self._oldest_tick, now=self._clock.now()):
            return TickPlan(())
        actor = Actor(_SERVICE, EventCause(event.id))

        async def read(scope: DigestDeskScope) -> tuple[tuple[HeldArticle, tuple[Step, ...]], ...]:
            return tuple(
                [
                    (held, steps(held.article, await scope.chunks.of(held.item_id), self._digesting.makers))
                    for held in await scope.articles.due(TICK_ARTICLES)
                ]
            )

        planned: list[tuple[HeldArticle, ModelError | None]] = []
        taken_up, started = 0, time.monotonic()
        for held, left in await self._units.run(actor, read):
            failure: ModelError | None = None
            before = taken_up
            for step in left:
                if taken_up == TICK_STEPS or (taken_up and time.monotonic() - started > START_WITHIN_SECONDS):
                    break
                taken_up += 1
                if (failure := await self._take(step, held, actor)) is not None:
                    break
            if taken_up > before or not left:  # with no step left, its digest is told now
                planned.append((held, failure))
            if failure == "unavailable":
                break
        return TickPlan(tuple(planned))

    async def _take(self, step: Step, held: HeldArticle, actor: Actor) -> ModelError | None:
        """One step: one model call, whose answer is kept at once. A chunk is known by its text, so the answer is good
        for a newer revision that came meanwhile and still holds the chunk."""
        key = step.chunk.key
        match step:
            case State(chunk=chunk):
                answer = await self._digesting.state(chunk, held.article)
            case Verify(chunk=chunk, facts=facts):
                answer = await self._digesting.verify(chunk, facts, held.article)
        match answer:
            case Err(error=error):
                return error
            case Ok(value=said):
                pass

        async def keep(scope: DigestDeskScope) -> None:
            now = await scope.articles.get_to_change(held.item_id)
            if now is None:
                return
            stored = await scope.chunks.of(now.item_id)
            verified = isinstance(step, Verify)
            if isinstance(step, Verify) and (key not in stored or stored[key].facts != step.facts):
                return  # the facts it checked are gone: others may bear their numbers now
            progress = progressed(
                now,
                stored,
                stated={} if verified else {key: said},
                verified={key: said} if verified else {},
                failure=None,
                makers=self._digesting.makers,
            )
            await scope.chunks.keep(now.item_id, progress.chunks)

        await self._units.run(actor, keep)
        return None

    async def apply(self, event: Envelope[Tick], prepared: TickPlan, scope: DigestDeskScope) -> Applied | Stale:
        told: list[OutgoingEvent] = []
        for read, failure in prepared.articles:
            held = await scope.articles.get_to_change(read.item_id)
            if held is None or not held.due:
                continue  # its own event brought a revision that needed no step
            told += await _moved_on(
                held,
                failure if held.revision == read.revision else None,
                makers=self._digesting.makers,
                scope=scope,
                emitter=self._emitter,
                cause=event,
            )
        return Applied(emit=tuple(told))
