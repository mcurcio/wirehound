"""What the desk holds of a story (only what a verdict reads) and the verdict it last gave. Pure."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, final

from checked_line.untrusted import UntrustedText
from contracts.ids import Host, StoryId
from contracts.internal.events import StoryChanged, StoryJudged
from interest_desk.domain.scoring import Scored, reason

MAX_ATTEMPTS: Final = 5
"""Failed judgements of one story version before it is no longer due (the verdict held stays)."""

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECOND: Final = timedelta(milliseconds=1)

type Held = Literal["told", "gone"]


@final
@dataclass(frozen=True, slots=True)
class LastVerdict:
    seq: int
    story_version: int
    profile_version: int


@final
@dataclass(frozen=True, slots=True)
class HeldStory:
    story_id: StoryId
    revision: int
    """The highest ``StoryChanged`` or ``StoryGone`` revision taken: an older one changes nothing."""
    version: int
    told_at: datetime
    headline: str
    opening: tuple[str, ...]
    """The summary's opening lines, as told."""
    publisher: Host
    """The lead's."""
    state: Held
    verdict: LastVerdict | None
    due: bool
    """Waits for a tick to judge it: its profile changed, or its last judgement could not finish."""
    attempts: int
    """Failed judgements of this version."""

    def text(self) -> UntrustedText:
        """What is embedded and shown to the judge: the headline and the opening, one line each."""
        return UntrustedText("\n".join((self.headline, *self.opening)))

    def judged_now(self, version: int) -> bool:
        """Whether a verdict on ``version`` is already held (a quiet join tells nothing new)."""
        return self.verdict is not None and self.verdict.story_version >= version


def held_of(event: StoryChanged, earlier: HeldStory | None) -> HeldStory:
    """``event``'s story as held, keeping ``earlier``'s verdict; due no longer when its version grew (the event's
    handler judges it). Its words are a checked headline and checked lines, so held as such."""
    opening = () if event.summary is None else tuple(str(line.line) for line in event.summary.opening)
    grew = earlier is None or event.version > earlier.version
    return HeldStory(
        story_id=event.story_id,
        revision=event.revision,
        version=event.version,
        told_at=event.told_at,
        headline=str(event.headline),
        opening=opening,
        publisher=event.lead.publisher,
        state="told",
        verdict=None if earlier is None else earlier.verdict,
        due=False if grew or earlier is None else earlier.due,
        attempts=0 if grew or earlier is None else earlier.attempts,
    )


def next_seq(held: LastVerdict | None, now: datetime) -> int:
    """One more than the last verdict's, or the time in milliseconds when that is more (as a story's version: a desk
    restored to an earlier time still counts up)."""
    return max((0 if held is None else held.seq) + 1, (now - _EPOCH) // _MILLISECOND)


def judged(story: HeldStory, scored: Scored, profile_version: int, now: datetime) -> tuple[HeldStory, StoryJudged]:
    """``story`` with its new verdict, no longer due, and the event that tells it."""
    seq = next_seq(story.verdict, now)
    event = StoryJudged(
        story_id=story.story_id,
        seq=seq,
        outcome=scored.outcome,
        story_version=story.version,
        profile_version=profile_version,
        score=scored.score,
        matched=scored.matched,
        reason=reason(scored),
        judged_at=now,
    )
    verdict = LastVerdict(seq=seq, story_version=story.version, profile_version=profile_version)
    return replace(story, verdict=verdict, due=False, attempts=0), event


def gone(story: HeldStory, revision: int, profile_version: int, now: datetime) -> tuple[HeldStory, StoryJudged]:
    """``story`` merged away or no more: held as gone, never due again, and the ``gone`` verdict that replaces its
    last one."""
    seq = next_seq(story.verdict, now)
    event = StoryJudged(
        story_id=story.story_id,
        seq=seq,
        outcome="gone",
        story_version=story.version,
        profile_version=profile_version,
        judged_at=now,
    )
    verdict = LastVerdict(seq=seq, story_version=story.version, profile_version=profile_version)
    return replace(story, revision=revision, state="gone", verdict=verdict, due=False, attempts=0), event


def failed(story: HeldStory) -> HeldStory:
    """One more failed judgement: still due until :data:`MAX_ATTEMPTS`, then no longer (its last verdict stays)."""
    attempts = story.attempts + 1
    return replace(story, due=attempts < MAX_ATTEMPTS, attempts=attempts)


def never_told(story_id: StoryId, revision: int, at: datetime) -> HeldStory:
    """A story the desk learns of only by its ``StoryGone``: held so that an older ``StoryChanged`` changes nothing."""
    return HeldStory(
        story_id=story_id,
        revision=revision,
        version=0,
        told_at=at,
        headline="",
        opening=(),
        publisher=Host(""),
        state="gone",
        verdict=None,
        due=False,
        attempts=0,
    )
