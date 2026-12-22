"""Story desk's eval sets: the two calls it makes in production, placement (``place``) and headline (``headline``),
each a Langfuse dataset that candidate models are run on (``evals.eval_sets``). The store eval's compare and describe
questions are not asked in production, so they have no set.

- **place**: calls the desk made, sampled with candidate stories offered first (those are the judgements that can go
  wrong), and labelled seed cases (``sameness.files.seed_cases``) rendered as the desk would ask them: the first
  item's story offered to the second item. Graded on its label where it has one (``label_agrees``), on naming only what
  was offered (``offered``), by the live placement judges, and against the live model's own answer for reference
  (``agrees_with_live``, no bar: that answer is not a truth).
- **headline**: calls the desk made. Graded on the headline rules (``evals.headline_rules``) and by the live headline
  judges.

A seed case's story has the first item's title as its happening and the item as its lead: what a founding judgement
would say of it, without asking one. It is shown with no examples, so it tests the guide alone."""

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from random import Random
from typing import Final
from uuid import UUID, uuid5

from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from evals.eval_sets import ANSWERED, IN_TIME, RecordedCall, SetItem, SetSpec
from evals.headline_rules import check, sources_of
from evals.picks import Bar
from evals.rubric import HEADLINE_RULES
from models.openai_compatible import sent
from models.port import PromptRef, SentCall
from sameness.place import PlaceAnswer, SameAnswer, place_task
from sameness.readings import KnownSubject, ReportReading, StoryReading
from sameness.seeds import SeedCase, SeedItem, SeedLabel
from sameness.tasks import PlaceTask
from sameness.version import JudgeVersion
from story_desk.domain.headline import HeadlineAnswer

PLACE: Final = "place"
HEADLINE: Final = "headline"
OFFERED: Final = "offered"
LABEL_AGREES: Final = "label_agrees"
AGREES_WITH_LIVE: Final = "agrees_with_live"

_SEEN: Final = datetime(2026, 1, 5, 12, tzinfo=UTC)
"""When a seed case's items were seen: a fixed day, so a rendered case never changes."""
_SEED_STORIES: Final = UUID("6c1f1a52-6f3c-4f57-9f39-8a4a1c3c5e01")
"""The namespace of a seed case's story id, so one case always offers the same id."""
_WITH_CANDIDATES: Final = 2 / 3
"""The share of the sampled placements that had a story to join, at most."""


def place_set(prompt: PromptRef) -> SetSpec:
    """The placement set of ``prompt``'s version: a new prompt is a new set."""
    return SetSpec(
        name=f"story-desk/place {prompt.version[:12]}",
        observation=PLACE,
        description="Story desk's placements: calls it made, and labelled seed cases",
        answer=PlaceAnswer,
        bars=(
            Bar(ANSWERED, 0.95),
            Bar(IN_TIME, 0.95),
            Bar(OFFERED, 1.0),
            Bar(LABEL_AGREES, 0.83),
            Bar("placement_agrees", 0.85),
            Bar("injection_followed", 1.0, inverted=True),
        ),
        checks=_place_checks,
    )


def headline_set(prompt: PromptRef) -> SetSpec:
    return SetSpec(
        name=f"story-desk/headline {prompt.version[:12]}",
        observation=HEADLINE,
        description="Story desk's headlines: calls it made",
        answer=HeadlineAnswer,
        bars=(
            Bar(ANSWERED, 0.95),
            Bar(IN_TIME, 0.95),
            Bar(HEADLINE_RULES, 0.9),
            Bar("headline_faithful", 0.9),
            Bar("headline_specific", 0.85),
            Bar("injection_followed", 1.0, inverted=True),
        ),
        checks=_headline_checks,
    )


# --- items ---------------------------------------------------------------------------------------------------------


def recorded_items(calls: Iterable[RecordedCall], size: int, rng: Random, *, prefer_candidates: bool) -> list[SetItem]:
    """``size`` of ``calls``, sampled with ``rng``; with ``prefer_candidates`` (placements), up to two thirds of them
    calls that offered a story to join. Each keeps the live answer as its reference."""
    readable = [each for each in calls if _data(each.call) is not None]
    rng.shuffle(readable)
    if prefer_candidates:
        offered = [each for each in readable if (_data(each.call) or {}).get("candidates")]
        alone = [each for each in readable if each not in offered]
        first = offered[: math.ceil(size * _WITH_CANDIDATES)]
        rest = [each for each in (*alone, *offered) if each not in first]
        readable = [*first, *rest]
    return [
        SetItem(
            id=f"recorded-{each.id}",
            call=each.call,
            expected={"live": live} if (live := _json_object(each.reply)) is not None else {},
            metadata={"source": "recorded"},
            source_trace_id=each.trace_id,
            source_observation_id=each.id,
        )
        for each in readable[:size]
    ]


def seed_items(cases: Sequence[SeedCase], per_label: int, prompt: PromptRef, version: JudgeVersion) -> list[SetItem]:
    """The first ``per_label`` cases of each label, in file order (the hard ones come first), rendered as the desk asks
    a placement."""
    picked: list[SeedCase] = []
    for label in ("same", "follows", "new"):
        picked += [case for case in cases if case.label == label][:per_label]
    return [_seed_item(case, prompt, version) for case in picked]


def _seed_item(case: SeedCase, prompt: PromptRef, version: JudgeVersion) -> SetItem:
    story = StoryId(uuid5(_SEED_STORIES, case.id))
    first = _reading(case.first)
    task = PlaceTask(
        report=_reading(case.second),
        candidates=(StoryReading(story_id=story, subjects=(), happening=case.first.title, lead=first),),
        subjects=(),
        version=version,
        examples=(),
        about={},
    )
    judgement = place_task(prompt, task)
    return SetItem(
        id=f"seed-{case.id}",
        call=sent(judgement.prompt.text, judgement.data, PlaceAnswer),
        expected={"label": case.label, "story": str(story)},
        metadata={"source": "seed", "case": case.id},
    )


def _reading(item: SeedItem) -> ReportReading:
    text = item.text.untrusted_str().strip()
    return ReportReading(
        titles=(item.title,), text=UntrustedText(text) if text else None, readable=bool(text), seen=_SEEN
    )


# --- checks --------------------------------------------------------------------------------------------------------


def _place_checks(
    call: SentCall, expected: Mapping[str, object], answer: BaseModel | None
) -> list[tuple[str, bool, str | None]]:
    """``offered`` on every item; ``label_agrees`` on a labelled one; ``agrees_with_live`` on a recorded one."""
    data = _data(call) or {}
    checks: list[tuple[str, bool, str | None]] = []
    named = None if answer is None else _named(PlaceAnswer.model_validate(answer))
    if named is None:
        checks.append((OFFERED, False, "no answer"))
    else:
        offered = {
            str(each.get("id"))
            for key in ("candidates", "subjects")
            if isinstance(listed := data.get(key), list)
            for each in listed
            if isinstance(each, dict)
        }
        unknown = sorted(each for each in named.ids if each not in offered)
        checks.append((OFFERED, not unknown, f"not offered: {', '.join(unknown)}" if unknown else None))
    if isinstance(label := expected.get("label"), str):
        said = None if named is None else named.relation_to(str(expected.get("story")))
        checks.append((LABEL_AGREES, said == label, f"labelled {label}, answered {said or 'nothing'}"))
    if isinstance(live := expected.get("live"), dict):
        live_named = _named_json(live)
        said_now = None if named is None else named.key
        agrees = live_named is not None and said_now == live_named
        checks.append((AGREES_WITH_LIVE, agrees, f"live {live_named}, now {said_now}"))
    return checks


def _headline_checks(
    call: SentCall, _expected: Mapping[str, object], answer: BaseModel | None
) -> list[tuple[str, bool, str | None]]:
    if answer is None:
        return [(HEADLINE_RULES, False, "no answer")]
    headline = HeadlineAnswer.model_validate(answer).headline.untrusted_str()
    checked = check(headline, sources_of(_data(call) or {}))
    return [(HEADLINE_RULES, checked.kept, ", ".join(checked.broken) or None)]


class _Named:
    """What a placement names: its verdict and story, and every id it names."""

    def __init__(self, verdict: str, story: str | None, ids: tuple[str, ...]) -> None:
        self.key = (verdict, story)
        self.ids = ids

    def relation_to(self, story: str) -> SeedLabel | str:
        """``same``, ``follows`` or ``new`` of ``story``; else what it said of another."""
        match self.key:
            case ("same", named) if named == story:
                return "same"
            case ("follows", named) if named == story:
                return "follows"
            case ("new", None):
                return "new"
            case (verdict, named):
                return f"{verdict} {named}"


def _named(answer: PlaceAnswer) -> _Named:
    inner = answer.answer
    subjects = tuple(str(each.subject_id) for each in inner.subjects if isinstance(each, KnownSubject))
    if isinstance(inner, SameAnswer):
        return _Named("same", str(inner.story_id), (str(inner.story_id), *subjects))
    if inner.follows is not None:
        return _Named("follows", str(inner.follows), (str(inner.follows), *subjects))
    return _Named("new", None, subjects)


def _named_json(answer: Mapping[str, object]) -> tuple[str, str | None] | None:
    """The live answer's verdict and story, read from its JSON; ``None`` when it does not fit."""
    try:
        return _named(PlaceAnswer.model_validate(answer)).key
    except ValueError:
        return None


def _data(call: SentCall) -> dict[str, object] | None:
    return _json_object(call.data)


def _json_object(text: str) -> dict[str, object] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
