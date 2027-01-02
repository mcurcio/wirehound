"""Placing one item revision: the decision (model calls, no transaction open across one) and its commit (one
transaction, no model call). The one placing core: the tick's handler and the store eval both run it, so placing and
evaluating share one definition.

A verdict is paid for once. It is kept (``ports.VerdictRepository``) before the words are asked for, and a later try of
the same revision takes it as it is while the judge would be asked the same question (:func:`_question`).

With a ``join_distance``, a report whose one story offered is that near joins it, and the judge is not asked."""

import asyncio
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Final, final

from contracts.ids import StoryId
from contracts.internal.events import Member
from events.handler import Stale
from models.port import TRACE_GROUP, TRACE_SESSION, Vector
from persistence.ports import Actor, CommandCause, UnitOfWork
from primitives.clock import Clock
from primitives.fingerprint import Fingerprint, fingerprint_of
from primitives.result import Err, Ok, Result
from sameness.examples import ReadingVectors, pick_examples
from sameness.judge import JudgeSetup, SamenessJudge
from sameness.readings import (
    GradedPair,
    PairId,
    ReportReading,
    StoryReading,
    SubjectId,
    SubjectReading,
    canonical_json,
)
from sameness.tasks import JudgeError, ModelFailed, New, PlaceTask, Same, Verdict
from sameness.version import JudgeVersion
from story_desk.app import failures
from story_desk.app.words import WordsJudge
from story_desk.domain.headline import StoryWords, words_of
from story_desk.domain.pictures import offered
from story_desk.domain.placement import (
    FinderRef,
    Founded,
    Joined,
    OfferedRef,
    PlacementId,
    PlacementRecord,
)
from story_desk.domain.story import (
    Story,
    found,
    gives_words,
    joined,
    reread,
    settled,
    sighted,
    told_by,
    worth_sending,
)
from story_desk.domain.telling import Telling
from story_desk.ports import Candidates, KeptVerdict, ReadyItem, StoryDeskScope

_READING: Final = Actor("story-desk", CommandCause("place"))
"""Of transactions that only read: it is written nowhere."""
_KEEPING: Final = Actor("story-desk", CommandCause("verdict"))

_LATE: Final = ModelFailed("unanswered")
"""No answer within the time a placing has: the same as a call that timed out by itself."""

_MOVED: Final = Stale("what the item was judged by has changed meanwhile")
_STORY_MOVED: Final = Stale("the story was written meanwhile")
_WORDS_MOVED: Final = Stale("who gives the story its words has changed meanwhile")


@final
@dataclass(frozen=True, slots=True)
class Judged:
    verdict: Verdict
    words: StoryWords | None
    """Of the story it founds, or of the story to which it gives its words (``story.gives_words``); ``None``
    otherwise."""


@final
@dataclass(frozen=True, slots=True)
class JudgeFailed:
    """The sameness judge gave no verdict. Past the revision's bound it is lost (counted): no story is founded without
    the judge."""

    error: JudgeError


@final
@dataclass(frozen=True, slots=True)
class WordsFailed:
    """The judge gave a verdict; the headline judge gave no words. Past the bound the verdict is carried out with the
    title's words (``headline.words_of(None, title)``)."""

    verdict: Verdict
    error: ModelFailed


type Outcome = Judged | JudgeFailed | WordsFailed


@final
@dataclass(frozen=True, slots=True)
class Decision:
    """What was decided for a ready item, and everything it rests on: what the placement record names, and what the
    commit re-checks."""

    placement_id: PlacementId
    item: ReadyItem
    held_story: StoryId | None
    """The story that held the item's last placed revision when it was judged; it is always among those offered."""
    report: ReportReading
    vector: Vector | None
    candidates: Candidates
    offered: tuple[StoryReading, ...]
    """What the judge was shown: the finder's stories and ``held_story``, as read from the records."""
    descriptions: tuple[Fingerprint, ...]
    """Each offered story's description fingerprint as the judge was shown it, in the order of ``offered``: read with
    the readings, so the placement record names what was shown even when a placement changes a story meanwhile."""
    subjects: tuple[SubjectReading, ...]
    examples: tuple[PairId, ...]
    version: JudgeVersion
    outcome: Outcome
    joined_within: float | None
    """The ``join_distance`` it joined under, with the judge not asked; ``None``: the judge was asked."""


@final
class Placing:
    def __init__(
        self,
        *,
        judge: SamenessJudge,
        words: WordsJudge,
        vectors: ReadingVectors,
        version: JudgeVersion,
        units: UnitOfWork[StoryDeskScope],
        clock: Clock,
        example_limit: int,
        seconds: float,
        join_distance: float | None,
    ) -> None:
        """``version``: the judge version in force, loaded once at start; every decision names it. ``seconds``: what one
        decision's model calls may take together; the call it runs out on is ``unanswered``. ``join_distance``: a report
        offered one story only, no farther away than this, is the same news without asking; ``None``: always ask."""
        self._judge = judge
        self._words = words
        self._vectors = vectors
        self._version = version
        self._units = units
        self._clock = clock
        self._example_limit = example_limit
        self._seconds = seconds
        self._join_distance = join_distance

    async def decide(self, item: ReadyItem, held_story: StoryId | None) -> Decision:
        """In order: the report's vector (``vectors``); the finder's candidates (a short read transaction); the readings
        of the stories offered (the finder's and ``held_story``) and of the subjects; the examples
        (``sameness.examples.pick_examples`` over ``version.examples``); the verdict kept of this very question, else
        ``judge.place``, whose verdict is kept in a transaction of its own (neither examples nor judge for a report
        very near the one story offered: :meth:`_very_near`); then the words of a story it founds, or
        of a story to which it gives its words (``story.gives_words``). A failed embedding is
        ``JudgeFailed(ModelFailed(...))``. Never holds a transaction across a model call."""
        until = asyncio.get_running_loop().time() + self._seconds
        placement_id = PlacementId(self._clock.new_id())
        report = item.reading()
        failed: ModelFailed | None = None
        match await _within(until, self._vectors.vectors([report]), _LATE.error):
            case Ok(value=(vector,)):
                pass
            case Ok():
                vector, failed = None, ModelFailed("malformed")
            case Err(error=error):
                vector, failed = None, ModelFailed(error)
        candidates, offered, descriptions, subjects = await self._units.run(
            _READING, lambda scope: _offered(scope, report, vector, held_story)
        )
        pairs: tuple[GradedPair, ...] = ()
        joined_within: float | None = None
        outcome: Outcome
        if failed is not None:
            outcome = JudgeFailed(failed)
        elif (near := self._very_near(candidates, offered)) is not None:
            joined_within = self._join_distance
            outcome = await self._told(item, near, _about(placement_id, item), until)
        else:
            picked = pick_examples(self._version.examples, [report], self._vectors, limit=self._example_limit)
            match await _within(until, picked, _LATE.error):
                case Err(error=error):
                    outcome = JudgeFailed(ModelFailed(error))
                case Ok(value=pairs):
                    about = _about(placement_id, item)
                    task = PlaceTask(report, offered, subjects, self._version, pairs, about)
                    placement_id, outcome = await self._judged(task, item, placement_id, until)
        return Decision(
            placement_id=placement_id,
            item=item,
            held_story=held_story,
            report=report,
            vector=vector,
            candidates=candidates,
            offered=offered,
            descriptions=descriptions,
            subjects=subjects,
            examples=tuple(pair.pair_id for pair in pairs),
            version=self._version,
            outcome=outcome,
            joined_within=joined_within,
        )

    def _very_near(self, candidates: Candidates, offered: tuple[StoryReading, ...]) -> Same | None:
        """The report joins the one story offered when meaning found it within ``join_distance``. With a second story
        offered, by meaning, by subject or because it holds the item, the judge chooses. Names no subjects: what the
        judge would have added (an alias, a new subject) is not learned."""
        if self._join_distance is None or candidates.nearest is None or candidates.nearest > self._join_distance:
            return None
        match offered:
            case (only,) if only.story_id == candidates.stories[0]:
                return Same(story_id=only.story_id, subjects=())
            case _:
                return None

    async def _judged(
        self, task: PlaceTask, item: ReadyItem, placement_id: PlacementId, until: float
    ) -> tuple[PlacementId, Outcome]:
        """A verdict kept comes with the placement id it was asked under, which the trace of that call names."""
        question = _question(self._judge.setup, task)
        kept = await self._units.run(_READING, lambda scope: scope.verdicts.kept(item.revision))
        if kept is None or kept.question != question:
            match await _within(until, self._judge.place(task), _LATE):
                case Err(error=refused):
                    return placement_id, JudgeFailed(refused)
                case Ok(value=verdict):
                    answered = KeptVerdict(placement_id, question, verdict)
            await self._units.run(_KEEPING, lambda scope: scope.verdicts.keep(item.revision, answered))
            kept = answered
        return kept.placement_id, await self._told(item, kept.verdict, _about(kept.placement_id, item), until)

    async def _told(self, item: ReadyItem, verdict: Verdict, about: Mapping[str, str], until: float) -> Outcome:
        """The verdict with the words a reader gets: of a story it founds (after the headline of the story it follows),
        or of a story it joins or reads again to which it gives its words (``story.gives_words``)."""
        match verdict:
            case New(follows=follows):
                earlier = None if follows is None else await self._units.run(_READING, lambda s: s.stories.get(follows))
                headline = None if earlier is None else earlier.telling.words.headline
            case Same(story_id=story_id):
                story = await self._units.run(_READING, lambda scope: scope.stories.get(story_id))
                if story is None or not gives_words(story, _member(item)):
                    return Judged(verdict, None)
                headline = None
        match await _within(until, self._words.words(item.words_reading(), earlier=headline, about=about), _LATE):
            case Ok(value=words):
                return Judged(verdict, words)
            case Err(error=error):
                return WordsFailed(verdict, error)

    async def commit(self, scope: StoryDeskScope, decision: Decision) -> list[Story] | Stale:
        """Carry out ``decision`` in ``scope``'s transaction; answers the stories whose record changed (one or none),
        told anew or quietly (``story.settled``).

        First ``placements.one_at_a_time``; then ``Stale`` when the item is no longer ready at the decided revision, a
        story other than ``held_story`` now holds it, or ``finder.still_holds`` is false. ``Judged``: subjects applied,
        the story founded or joined, and told anew when the decision brought it words (``Stale`` when it ``moved``, or
        when whether the item gives the story its words is no longer what was decided), the placement record appended,
        the finder's projection kept current, the waiting work done, the kept verdict forgotten, ``answers.note``
        when the judge was asked.
        ``JudgeFailed`` and ``WordsFailed``: handed to ``story_desk.app.failures.put_back``; ``WordsFailed`` past its
        bound is carried out with the title's words."""
        await scope.placements.one_at_a_time()
        item = await scope.held.ready(decision.item.item_id)
        if (
            item is None
            or item.revision != decision.item.revision
            or await scope.stories.story_of_item(item.item_id) != decision.held_story
        ):
            return _MOVED
        match decision.outcome:
            case JudgeFailed(error=error):
                await failures.put_back(scope, item, error, "judge")
                return []
            case Judged(verdict=verdict, words=words):
                pass
            case WordsFailed(verdict=verdict, error=error):
                words = None
        if not await scope.finder.still_holds(decision.report, decision.vector, decision.candidates):
            return _MOVED
        if isinstance(decision.outcome, WordsFailed):
            if await failures.put_back(scope, item, decision.outcome.error, "words") == "parked":
                return []
            words = words_of(None, item.title, readable=False)
        return await self._carry_out(scope, decision, item, verdict, words)

    async def _carry_out(
        self, scope: StoryDeskScope, decision: Decision, item: ReadyItem, verdict: Verdict, words: StoryWords | None
    ) -> list[Story] | Stale:
        named = await scope.subjects.apply(
            verdict.subjects if isinstance(verdict, Same) else verdict.description.subjects,
            under=self._version.guide.fingerprint,
            new_id=lambda: SubjectId(self._clock.new_id()),
        )
        now = self._clock.now()
        member = _member(item)
        offers = offered(member, item.evidence)
        before: Story | None
        match verdict:
            case Same(story_id=story_id):
                before = await scope.stories.get(story_id)
                if before is None:
                    return _STORY_MOVED
                if (words is not None) != gives_words(before, member):
                    return _WORDS_MOVED
                if any(each.item_id == item.item_id for each in before.members):
                    after = reread(before, member, offers, named, now=now)
                else:
                    after = joined(before, member, offers, named, item.sighting.sighted_at, now=now)
                if words is not None:
                    after = told_by(after, Telling.of(member, item.evidence, decision.report, words), now=now)
                after = settled(before, after, now=now)
                outcome: Joined | Founded = Joined(story_id)
            case New(description=description, follows=follows):
                before = None
                words = words or words_of(None, item.title, readable=False)
                after = found(
                    member,
                    offers,
                    Telling.of(member, item.evidence, decision.report, words),
                    description,
                    named,
                    # What an address says now was not there when it was first seen: another story tells that.
                    item.sighting.sighted_at if decision.held_story is None else item.last_sighted_at,
                    follows,
                    held=decision.held_story is not None,
                    now=now,
                )
                outcome = Founded(after.story_id, follows)
        after = sighted(after, item.last_sighted_at, now=now)
        if await scope.stories.save(after, over=None if before is None else before.revision) == "moved":
            return _STORY_MOVED
        record = PlacementRecord(
            placement_id=decision.placement_id,
            report=item.revision,
            outcome=outcome,
            cause="arrived",
            judge=self._judge.setup,
            version=self._version.ref,
            examples_read=decision.examples,
            finder=FinderRef(version=decision.candidates.finder, mark=decision.candidates.mark),
            offered=OfferedRef(
                stories=tuple(story.story_id for story in decision.offered),
                subjects=tuple(subject.subject_id for subject in decision.subjects),
                descriptions=decision.descriptions,
            ),
            subjects=verdict.subjects if isinstance(verdict, Same) else verdict.description.subjects,
            joined_within=decision.joined_within,
        )
        if await scope.placements.append(record) == "held":
            return Stale("the placement is recorded already")
        if words is not None and decision.vector is not None:  # the lead's vector, with the lead's words
            await scope.finder.recorded(after.story_id, decision.vector)
        await scope.waiting.done(item.revision.subject)
        await scope.verdicts.forget(item.item_id)
        if decision.joined_within is None:  # else the judge was not asked: nothing shows that it answers
            await scope.answers.note()
        return [after] if worth_sending(before, after) else []


async def _within[T, E](until: float, asked: Awaitable[Result[T, E]], late: E) -> Result[T, E]:
    """``asked``, given up at ``until`` (the event loop's time) as ``Err(late)``."""
    try:
        async with asyncio.timeout_at(until):
            return await asked
    except TimeoutError:
        return Err(late)


def _about(placement_id: PlacementId, item: ReadyItem) -> dict[str, str]:
    return {
        TRACE_GROUP: str(placement_id),
        TRACE_SESSION: item.item_id,
        "revision": str(item.revision.revision),
    }


def _question(setup: JudgeSetup, task: PlaceTask) -> Fingerprint:
    """Names everything a verdict rests on: the judge (its prompt, model and version), what it reads of the
    item, and the stories, subjects and examples shown beside it, each whole. So a kept verdict needs no rule of its own
    for when it is out of date. Of the item only ``seen`` is left out: a list page shows most items again at every read,
    and that moves it without the item saying anything new."""
    return fingerprint_of(
        canonical_json(
            {
                "prompt": setup.prompt,
                "model": setup.model,
                "version": task.version.fingerprint,
                "report": task.report.model_dump(mode="json", exclude={"seen"}),
                "stories": [story.model_dump(mode="json") for story in task.candidates],
                "subjects": [subject.model_dump(mode="json") for subject in task.subjects],
                "examples": [pair.pair_id for pair in task.examples],
            }
        )
    )


async def _offered(
    scope: StoryDeskScope, report: ReportReading, vector: Vector | None, held_story: StoryId | None
) -> tuple[Candidates, tuple[StoryReading, ...], tuple[Fingerprint, ...], tuple[SubjectReading, ...]]:
    """The finder's answer, what the judge reads of the stories it names (and of the one holding the item, always
    offered) with their descriptions' fingerprints, and what it reads of the subjects.

    A reading and its fingerprint are read in one transaction, not one snapshot: in M1 a description is written once,
    when its story is founded, so they agree. Whatever comes to rewrite descriptions (M4) must read both at once."""
    candidates = await scope.finder.candidates(report, vector)
    shown = list(candidates.stories)
    if held_story is not None and held_story not in shown:
        shown.append(held_story)
    offered = await scope.stories.readings(shown)
    stories = {story.story_id: story for story_id in shown if (story := await scope.stories.get(story_id)) is not None}
    descriptions = tuple(stories[reading.story_id].description.fingerprint for reading in offered)
    return candidates, offered, descriptions, await scope.subjects.readings(candidates.subjects)


def _member(item: ReadyItem) -> Member:
    first = item.sighting
    return Member(
        item_id=first.item_id,
        revision=item.evidence.revision,
        readable=item.evidence.readable,
        source_id=first.source_id,
        publisher=first.publisher,
        link=first.link,
    )
