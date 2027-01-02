"""Story desk's eval sets: the two calls it makes in production, placement (``place``) and headline (``headline``),
each kept as a Langfuse dataset that candidate models are run on (``evals.eval_sets``). The store eval's compare and
describe questions are not asked in production, so they have no set. Pure: no I/O.

- **place**: calls the desk made, sampled with candidate stories offered first (those are the judgements that can go
  wrong), and labelled seed cases (``sameness.files.seed_cases``) rendered as the desk would ask them: the first
  item's story offered to the second item. Graded on its label where it has one (``label_agrees``), on naming only what
  was offered (``offered``), by the live placement judges, and against the live model's own answer for reference
  (``agrees_with_live``, no bar: that answer is not a truth).
- **headline**: calls the desk made. Graded on the headline rules (``evals.headline_rules``) and by the live headline
  judges.

A set's name holds what its items were asked with (the prompt's version, and for placement the judge version's
fingerprint), and only the desk's calls asked with those are taken. A seed case's story has the first item's title as
its happening and the item as its lead: what a founding judgement would say of it, without asking one. It is shown
with no examples, so it tests the guide alone."""

import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from random import Random
from typing import Final, final
from uuid import UUID, uuid5

from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from evals.headline_rules import check, sources_of
from evals.picks import Bar
from evals.rubric import HEADLINE_RULES
from evals.sets import ANSWERED, IN_TIME, RecordedCall, SetItem, SetSpec
from models.port import PromptRef, SentCall
from models.wire import sent
from primitives.fingerprint import short_of
from sameness.place import NewAnswer, PlaceAnswer, SameAnswer, not_offered, place_task
from sameness.readings import ReportReading, StoryReading
from sameness.seeds import SeedCase, SeedItem
from sameness.tasks import PlaceTask
from sameness.version import JudgeVersion
from story_desk.domain.headline import HeadlineAnswer

PLACE: Final = "place"
HEADLINE: Final = "headline"
OFFERED: Final = "offered"
LABEL_AGREES: Final = "label_agrees"
AGREES_WITH_LIVE: Final = "agrees_with_live"

_SEEN: Final = datetime(2026, 1, 5, 12, tzinfo=UTC)
"""When a seed case's first item was seen: a fixed day, so a rendered case never changes."""
_LATER: Final = timedelta(hours=6)
"""How long after it its second item was seen."""
_SEED_STORIES: Final = UUID("6c1f1a52-6f3c-4f57-9f39-8a4a1c3c5e01")
"""The namespace of a seed case's story id, so one case always offers the same id."""
_OTHERS_TOLD: Final = 3
"""How many other prompt versions a stocking report names."""
_WITH_CANDIDATES: Final = 2 / 3
"""The share of the sampled placements that had a story to join, at most."""


def place_set(prompt: PromptRef, version: JudgeVersion) -> SetSpec:
    """The placement set of ``prompt``'s version and the judge ``version``: either new is a new set."""
    return SetSpec(
        name=f"story-desk/place {short_of(prompt.version)} {short_of(version.fingerprint)}",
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
    """The headline set of ``prompt``: its version and its text's hash, since the file can change under one version."""
    text = sha256(prompt.text.encode()).hexdigest()[:8]
    return SetSpec(
        name=f"story-desk/headline {prompt.version}-{text}",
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


def asked_with(
    calls: Iterable[RecordedCall], prompt: PromptRef, version: JudgeVersion | None = None
) -> list[RecordedCall]:
    """The calls asked with ``prompt`` (and, for a placement, the judge ``version``, as their traces say). A call was
    asked with it when its instructions begin with the prompt's text: what was sent, not a trace's ``prompt_version``,
    which the headline calls' traces lack."""
    text = prompt.text.rstrip()
    return [
        each
        for each in calls
        if each.call.instructions.startswith(text)
        and (version is None or each.about.get("version") == version.fingerprint)
    ]


def stocked(calls: Sequence[RecordedCall], taken: Sequence[RecordedCall]) -> str:
    """How many of the window's readable ``calls`` were ``taken`` (asked with the set's prompt and judge version), and
    the prompt versions the others were asked with: so a set with no recorded items says why."""
    ids = {each.id for each in taken}
    others = Counter(
        f"{each.about.get('prompt_version', 'none')} {each.about.get('version', '')}".strip()
        for each in calls
        if each.id not in ids
    )
    told = ", ".join(f"{count} with {asked}" for asked, count in others.most_common(_OTHERS_TOLD))
    return f"{len(taken)} of {len(calls)} recorded calls asked with this set's prompt" + (
        f"; others: {told}" if told else ""
    )


def recorded_items(calls: Iterable[RecordedCall], size: int, rng: Random, *, prefer_candidates: bool) -> list[SetItem]:
    """``size`` of ``calls``, sampled with ``rng``; with ``prefer_candidates`` (placements), up to two thirds of them
    calls that offered a story to join. Each keeps the live answer as its reference."""
    readable = [each for each in calls if _json_object(each.call.data) is not None]
    rng.shuffle(readable)
    if prefer_candidates:
        offered = [each for each in readable if (_json_object(each.call.data) or {}).get("candidates")]
        alone = [each for each in readable if each not in offered]
        first = offered[: math.ceil(size * _WITH_CANDIDATES)]
        readable = [*first, *(each for each in (*alone, *offered) if each not in first)]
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
    lead = _reading(case.first, _SEEN)
    task = PlaceTask(
        report=_reading(case.second, _SEEN + _LATER),
        candidates=(StoryReading(story_id=story, subjects=(), happening=case.first.title, lead=lead),),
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


def _reading(item: SeedItem, seen: datetime) -> ReportReading:
    text = item.text.untrusted_str().strip()
    return ReportReading(
        titles=(item.title,), text=UntrustedText(text) if text else None, readable=bool(text), seen=seen
    )


# --- checks --------------------------------------------------------------------------------------------------------


@final
@dataclass(frozen=True, slots=True)
class Said:
    """What a placement says: ``same``, ``follows`` or ``new``, and the story it joins or follows."""

    verdict: str
    story: str | None

    def __str__(self) -> str:
        return self.verdict if self.story is None else f"{self.verdict} {self.story}"


def said(answer: SameAnswer | NewAnswer) -> Said:
    if isinstance(answer, SameAnswer):
        return Said("same", str(answer.story_id))
    return Said("new", None) if answer.follows is None else Said("follows", str(answer.follows))


def _place_checks(
    call: SentCall, expected: Mapping[str, object], answered: BaseModel
) -> list[tuple[str, bool, str | None]]:
    """``offered`` on every answer; ``label_agrees`` on a labelled item; ``agrees_with_live`` on a recorded one."""
    answer = PlaceAnswer.model_validate(answered).answer
    data = _json_object(call.data) or {}
    unknown = not_offered(answer, stories=_ids(data, "candidates"), subjects=_ids(data, "subjects"))
    checks: list[tuple[str, bool, str | None]] = [
        (OFFERED, not unknown, f"not offered: {', '.join(map(str, unknown))}" if unknown else None)
    ]
    now = said(answer)
    if isinstance(label := expected.get("label"), str):
        # The label of the case's own story; an answer about another story says that story's id.
        told = now.verdict if now.story in (None, expected.get("story")) else str(now)
        checks.append((LABEL_AGREES, told == label, f"labelled {label}, answered {told}"))
    if isinstance(live := expected.get("live"), dict):
        try:
            then: Said | None = said(PlaceAnswer.model_validate(live).answer)
        except ValueError:
            then = None
        checks.append((AGREES_WITH_LIVE, now == then, f"live {then}, now {now}"))
    return checks


def _headline_checks(
    call: SentCall, _expected: Mapping[str, object], answered: BaseModel
) -> list[tuple[str, bool, str | None]]:
    headline = HeadlineAnswer.model_validate(answered).headline.untrusted_str()
    checked = check(headline, sources_of(_json_object(call.data) or {}))
    return [(HEADLINE_RULES, checked.kept, ", ".join(checked.broken) or None)]


def _ids(data: Mapping[str, object], key: str) -> set[UUID]:
    listed = data.get(key)
    found: set[UUID] = set()
    for each in listed if isinstance(listed, list) else ():
        if isinstance(each, dict):
            try:
                found.add(UUID(str(each.get("id"))))
            except ValueError:
                continue
    return found


def _json_object(text: str) -> dict[str, object] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
