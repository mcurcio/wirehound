"""The store eval's runner: the seed cases through the whole desk (finder, judge, records on a scratch store), the same
placing core the service runs (system page, "Design it twice: the store"). It measures the finder's whole job (is the
first item's story among the second's candidates?), wrong joins and splits with the same judge and guide, and model
calls and seconds per item. Replaces PR 2's ``evaluate-placement``."""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from typing import Final, final
from urllib.parse import urlsplit

from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle
from events.handler import Stale
from models.port import JudgeTask, ModelError, ModelPort, Vector
from persistence.ports import Actor, CommandCause, UnitOfWork
from primitives.clock import Clock
from primitives.errors import Unavailable
from primitives.result import Result
from sameness.seeds import SeedCase, SeedItem
from sameness.tasks import ModelFailed, New, Same, Verdict
from story_desk.app.placing import Decision, Judged, JudgeFailed, Placing, WordsFailed
from story_desk.domain.attempts import reason_of
from story_desk.ports import ReadyItem, StoryDeskScope

_STORE_EVAL: Final = Actor("story-desk", CommandCause("store-eval"))
_SOURCE: Final = SourceId("seed-cases")
_ROUNDS: Final = 5
"""How often an item is decided again when its commit finds it stale, before the eval gives up on the store."""
_NOT_NOW: Final = frozenset({"unavailable", "unanswered"})


@final
class CountedModels:
    """A ``ModelPort`` that counts the calls it passes on, so a case's calls can be read off."""

    def __init__(self, models: ModelPort) -> None:
        self._models = models
        self._calls = 0

    @property
    def calls(self) -> int:
        return self._calls

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        self._calls += 1
        return await self._models.embed(texts)

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        self._calls += 1
        return await self._models.judge(task)


@final
@dataclass(frozen=True, slots=True)
class Measured:
    case: SeedCase
    answer: str
    """``same``, ``follows`` or ``new`` of the case's own first story; ``same as <id>`` or ``follows <id>`` when it
    named another case's story; else why there was no verdict (``attempts.reason_of``)."""
    found_first: bool
    """The first item's story was among the second's candidates (the finder's whole job)."""
    model_calls: int
    """Of placing the second item."""
    seconds: float
    """Of placing the second item, by the clock."""

    @property
    def wrong_join(self) -> bool:
        """News lost: it joined a story that does not tell it."""
        return self.answer.startswith("same") and (self.answer, self.case.label) != ("same", "same")

    @property
    def wrong_split(self) -> bool:
        """News repeated: ``same`` judged otherwise."""
        return self.case.label == "same" and (self.answer in {"new", "follows"} or self.answer.startswith("follows "))


class StoreNotEmpty(Exception):
    """The store holds placements already: the store eval runs on a scratch store only, never on a desk's records."""


async def measure(
    cases: Sequence[SeedCase],
    *,
    placing: Placing,
    units: UnitOfWork[StoryDeskScope],
    counted: CountedModels,
    clock: Clock,
) -> tuple[Measured, ...]:
    """Every case's first item placed (founding stories), then each second item placed among all of them, one at a
    time, through ``placing.decide`` and ``placing.commit``. A second item with the first's link is that address's
    next revision. A verdict-less decision is measured, never committed.

    Raises :class:`StoreNotEmpty` before placing anything when ``PlacementLog.is_empty`` is false, and
    ``primitives.errors.Unavailable`` when the models answer ``unavailable`` or ``unanswered``: half a measurement would
    look like a result."""
    if not await units.run(_STORE_EVAL, lambda scope: scope.placements.is_empty()):
        raise StoreNotEmpty("the store holds placements: the store eval runs on an empty scratch store only")
    firsts: dict[str, StoryId | None] = {}
    for case in cases:
        await _place(case.first, 1, placing=placing, units=units, clock=clock)
        firsts[case.id] = await units.run(_STORE_EVAL, partial(_story_of, _item_id(case.first)))
    told = {story: case for case, story in firsts.items() if story is not None}
    measured: list[Measured] = []
    for case in cases:
        revision = 2 if case.second.link == case.first.link else 1
        before, started = counted.calls, clock.now()
        decision = await _place(case.second, revision, placing=placing, units=units, clock=clock)
        founded = firsts[case.id]
        measured.append(
            Measured(
                case=case,
                answer=_answer(decision, founded, told),
                found_first=founded is not None and founded in decision.candidates.stories,
                model_calls=counted.calls - before,
                seconds=(clock.now() - started).total_seconds(),
            )
        )
    return tuple(measured)


async def _place(
    seed: SeedItem, revision: int, *, placing: Placing, units: UnitOfWork[StoryDeskScope], clock: Clock
) -> Decision:
    """``seed`` held as an item at ``revision`` (both halves), decided, and committed when there is a verdict."""
    sighting, evidence = _item(seed, revision, clock)

    async def hold(scope: StoryDeskScope) -> None:
        await scope.held.hold_sighting(sighting)
        await scope.held.hold_evidence(evidence)

    await units.run(_STORE_EVAL, hold)
    for _ in range(_ROUNDS):
        ready = await units.run(_STORE_EVAL, lambda scope: _ready(scope, sighting.item_id))
        if ready is None:
            raise RuntimeError(f"seed item {seed.link} is not ready to place")
        decision = await placing.decide(*ready)
        if isinstance(decision.outcome, JudgeFailed | WordsFailed):
            _refuse_outage(decision)
            return decision
        committed = await units.run(_STORE_EVAL, partial(placing.commit, decision=decision))
        if not isinstance(committed, Stale):
            return decision
    raise RuntimeError(f"seed item {seed.link}: every commit found what it was decided by moved")


async def _story_of(item_id: ItemId, scope: StoryDeskScope) -> StoryId | None:
    return await scope.stories.story_of_item(item_id)


async def _ready(scope: StoryDeskScope, item_id: ItemId) -> tuple[ReadyItem, StoryId | None] | None:
    item = await scope.held.ready(item_id)
    return None if item is None else (item, await scope.stories.story_of_item(item_id))


def _refuse_outage(decision: Decision) -> None:
    """Half a measurement would look like a result."""
    match decision.outcome:
        case JudgeFailed(error=ModelFailed(error=error)) | WordsFailed(error=ModelFailed(error=error)) if (
            error in _NOT_NOW
        ):
            raise Unavailable("the model endpoint")
        case _:
            pass


def _answer(decision: Decision, first: StoryId | None, told: dict[StoryId, str]) -> str:
    verdict: Verdict
    match decision.outcome:
        case JudgeFailed(error=error):
            return reason_of(error, "judge")
        case Judged(verdict=verdict) | WordsFailed(verdict=verdict):
            pass
    match verdict:
        case Same(story_id=story_id):
            return "same" if story_id == first else f"same as {told.get(story_id) or story_id}"
        case New(follows=follows):
            if follows is None:
                return "new"
            return "follows" if follows == first else f"follows {told.get(follows) or follows}"


def _item_id(seed: SeedItem) -> ItemId:
    return ItemId(sha256(seed.link.encode()).hexdigest())


def _item(seed: SeedItem, revision: int, clock: Clock) -> tuple[ItemSeen, ItemEvidence]:
    """The two halves Sourcing would send of ``seed``: one source, read now; the page's text when it has one."""
    now, item_id = clock.now(), _item_id(seed)
    sighting = ItemSeen(
        item_id=item_id,
        read_id=ReadId(f"{_SOURCE}@{now:%Y-%m-%dT%H:%MZ}-{revision}"),
        link=seed.link,
        source_id=_SOURCE,
        publisher=Host((urlsplit(seed.link).hostname or "").removeprefix("www.")),
        title=seed.title,
        sighted_at=now,
    )
    evidence = ItemEvidence(
        item_id=item_id,
        revision=revision,
        source_titles=(SourceTitle(source_id=_SOURCE, title=seed.title, since=revision),),
        title=seed.title,
        title_since=revision,
        text=seed.text,
        readable=bool(seed.text.untrusted_str().strip()),
    )
    return sighting, evidence
