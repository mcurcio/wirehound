"""Judging: stories scored against the profile in force, with the embedding model, and a borderline story settled by one
tool-less call to the judge model. No transaction is open here (rule 3)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, final

from pydantic import BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from contracts.published import Profile
from interest_desk.domain.scoring import NO_PROFILE, ProfileVectors, Scored, profile_texts, score, settle, with_vectors
from interest_desk.domain.story import HeldStory
from models.port import JudgeDatum, JudgeTask, ModelError, ModelPort, PromptRef
from primitives.result import Err, Ok, Result

BORDERLINE_CALLS: Final = 3
"""Judge-model calls one judgement makes at most (placeholder). A tick judges many stories with one embedding call;
a borderline story past this many waits for the next tick, so one reply stays well inside the hop's call timeout."""


class BorderlineAnswer(BaseModel):
    """What the judge may answer: ``keep`` or ``drop``, and the id of the interest it matched. Anything else, or an
    unknown id, leaves the embedding's outcome (``keep`` with an unknown id keeps it with the embedding's best)."""

    model_config = ConfigDict(frozen=True)

    decision: UntrustedText
    interest: UntrustedText | None = None


@final
@dataclass(frozen=True, slots=True)
class Judgement:
    story_id: StoryId
    version: int
    """The story version judged."""
    scored: Scored
    profile_version: int
    """``0``: no profile yet."""


@final
@dataclass(frozen=True, slots=True)
class Judged:
    """The stories judged, and those left for a later tick (past :data:`BORDERLINE_CALLS`)."""

    judgements: tuple[Judgement, ...]
    left: tuple[StoryId, ...]


class Judging:
    """One per process. Holds the vectors of the profile version last used, so a story costs one embedding of its own
    text while the profile stays the same."""

    def __init__(self, *, models: ModelPort, prompt: PromptRef) -> None:
        self._models = models
        self._prompt = prompt
        self._held: ProfileVectors | None = None

    async def judge(self, stories: Sequence[HeldStory], profile: Profile | None) -> Result[Judged, ModelError]:
        """Every story in ``stories`` judged against ``profile``: none, the trivial keep; else one embedding call for
        the stories' texts and, unless held, the profile's lines; then at most :data:`BORDERLINE_CALLS` judge calls.
        ``Err`` when the embedding fails; a failed judge call keeps the embedding's outcome."""
        if profile is None:
            return Ok(Judged(tuple(Judgement(each.story_id, each.version, NO_PROFILE, 0) for each in stories), ()))
        if not stories:
            return Ok(Judged((), ()))
        held = self._held if self._held is not None and self._held.profile == profile else None
        lines = () if held is not None else profile_texts(profile)
        match await self._models.embed((*(each.text() for each in stories), *lines)):
            case Err(error=error):
                return Err(error)
            case Ok(value=vectors):
                pass
        if len(vectors) != len(stories) + len(lines):
            return Err("malformed")
        if held is None:
            held = with_vectors(profile, vectors[len(stories) :])
            self._held = held
        judgements: list[Judgement] = []
        left: list[StoryId] = []
        calls = 0
        for story, vector in zip(stories, vectors[: len(stories)], strict=True):
            scored = score(vector, story.publisher, held)
            if scored.borderline:
                if calls == BORDERLINE_CALLS:
                    left.append(story.story_id)
                    continue
                calls += 1
                scored = await self._settle(story, scored, profile)
            judgements.append(Judgement(story.story_id, story.version, scored, profile.version))
        return Ok(Judged(tuple(judgements), tuple(left)))

    async def _settle(self, story: HeldStory, scored: Scored, profile: Profile) -> Scored:
        task = JudgeTask(
            prompt=self._prompt,
            data=_borderline_data(story, profile),
            answer=BorderlineAnswer,
            about={"story": str(story.story_id), "profile": str(profile.version)},
        )
        match await self._models.judge(task):
            case Ok(value=answer):
                decision = _decision(answer.decision)
                if decision is None:
                    return scored
                named = None if answer.interest is None else answer.interest.untrusted_str().strip()
                return settle(scored, decision, named, profile)
            case Err():
                return scored


def _decision(text: UntrustedText) -> Literal["keep", "drop"] | None:
    match text.untrusted_str().strip().lower():
        case "keep":
            return "keep"
        case "drop":
            return "drop"
        case _:
            return None


def _borderline_data(story: HeldStory, profile: Profile) -> dict[str, JudgeDatum]:
    """The story and the profile's labelled lines, as data: never instructions."""
    return {
        "story": {
            "headline": UntrustedText(story.headline),
            "opening": tuple(UntrustedText(line) for line in story.opening),
        },
        "interests": tuple(
            {"id": UntrustedText(each.id), "label": each.label, "about": each.about} for each in profile.interests
        ),
        "mutes": tuple({"label": each.label, "about": each.about} for each in profile.mutes),
    }
