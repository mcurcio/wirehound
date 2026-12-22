"""Digest desk's event handlers. ``ArticleRendered`` holds the item's newest revision and takes the first steps of its
chunks (``domain.article.steps``: state, then verify); ``Tick`` takes the steps still due, the newest read article
first. Either tells the revision's ``ArticleDigest`` once every chunk of it is verified. A withheld article is told at
once, with no model call.

A state step runs only while the day's allowance of digest-model calls lasts (``app.allowance``); once it is spent,
state steps wait (no attempt counted, the article still due) and verify steps still run.

Each step is one model call, and a reply takes at most a few steps (:data:`EVENT_STEPS`, :data:`TICK_STEPS`) and at
most one per chunk, so it stays well inside the hop's call timeout; an article is digested over several replies, each
step's result kept, so a retry repeats only the step whose call failed.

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
from digest_desk.app.allowance import DailyAllowance, ReplyAllowance
from digest_desk.app.digesting import Digesting
from digest_desk.domain.article import HeldArticle, State, Step, StoredChunk, Verify, progressed, steps, taken, withheld
from digest_desk.ports import DigestDeskScope
from events.emitter import Emitter
from events.handler import Applied, Stale
from models.port import ModelError
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.result import Err, Ok

_LOG: Final = logging.getLogger(__name__)

EVENT_STEPS: Final = 2
"""Steps an ``ArticleRendered`` reply takes at most (placeholder); ticks take the rest."""
TICK_STEPS: Final = 2
"""Steps one tick takes at most, over every due article (placeholder)."""
TICK_ARTICLES: Final = 16
"""Due articles one tick reads at most."""
START_WITHIN_SECONDS: Final = 5.0
"""A reply starts another step only this soon after its first (placeholder): each step is one call, bounded by the
model timeout, so the reply then ends inside the hop's call timeout."""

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


async def _digest(
    digesting: Digesting,
    due: Sequence[Step],
    held: HeldArticle,
    started: float,
    *,
    budget: int,
    allowance: ReplyAllowance,
) -> _Work:
    """Each step in turn, at most ``budget`` calls, up to the first call that fails, starting none past
    :data:`START_WITHIN_SECONDS` after ``started`` (``time.monotonic``); a state step the day's allowance refuses is
    passed over."""
    stated: dict[str, tuple[Fact, ...]] = {}
    verified: dict[str, tuple[Fact, ...]] = {}
    for step in due:
        if len(stated) + len(verified) == budget:
            break
        if (stated or verified) and time.monotonic() - started > START_WITHIN_SECONDS:
            break
        match step:
            case State(chunk=chunk):
                if not await allowance.take():
                    continue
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
    digesting: Digesting,
    scope: DigestDeskScope,
    emitter: Emitter,
    cause: Envelope[C],
) -> tuple[OutgoingEvent, ...]:
    progress = progressed(
        held, stored, stated=work.stated, verified=work.verified, failure=work.failure, makers=digesting.makers
    )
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


@final
@dataclass(frozen=True, slots=True)
class ArticlePlan:
    read: _Read
    held: HeldArticle | None
    """The revision as it will be held; ``None``: an older revision, nothing to do."""
    work: _Work


class ArticleRenderedHandler:
    def __init__(
        self, digesting: Digesting, allowance: DailyAllowance, units: UnitOfWork[DigestDeskScope], emitter: Emitter
    ) -> None:
        self._digesting = digesting
        self._allowance = allowance
        self._units = units
        self._emitter = emitter

    async def prepare(self, event: Envelope[ArticleRendered], attempt: int) -> ArticlePlan:
        article = event.data

        async def read(scope: DigestDeskScope) -> _Read:
            return await _read(scope, await scope.articles.get(article.item_id))

        actor = Actor(_SERVICE, EventCause(event.id))
        read_now = await self._units.run(actor, read)
        if read_now.held is not None and article.revision <= read_now.held.revision:
            return ArticlePlan(read_now, None, _NOTHING)
        held = taken(article, read_now.held)
        stored = read_now.stored if read_now.held is not None else {}
        if withheld(article) is not None:
            return ArticlePlan(read_now, held, _NOTHING)
        due = steps(article, stored, self._digesting.makers)
        work = await _digest(
            self._digesting,
            due,
            held,
            time.monotonic(),
            budget=EVENT_STEPS,
            allowance=self._allowance.for_reply(actor),
        )
        return ArticlePlan(read_now, held, work)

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
    """Each due article as read (``held`` set), and the steps taken of it."""


class TickHandler:
    """Takes up to :data:`TICK_STEPS` steps of the due articles, the newest read first, so the day's allowance goes to
    fresh news. A rate limit or an endpoint that answers nobody stops the tick: the next one tries again."""

    def __init__(
        self, digesting: Digesting, allowance: DailyAllowance, units: UnitOfWork[DigestDeskScope], emitter: Emitter
    ) -> None:
        self._digesting = digesting
        self._allowance = allowance
        self._units = units
        self._emitter = emitter

    async def prepare(self, event: Envelope[Tick], attempt: int) -> TickPlan:
        async def read(scope: DigestDeskScope) -> tuple[_Read, ...]:
            return tuple([await _read(scope, held) for held in await scope.articles.due(TICK_ARTICLES)])

        actor = Actor(_SERVICE, EventCause(event.id))
        due = await self._units.run(actor, read)
        allowance = self._allowance.for_reply(actor)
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
            work = await _digest(self._digesting, left, held, started, budget=budget, allowance=allowance)
            if work == _NOTHING:  # its state steps wait for the day's allowance
                continue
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
