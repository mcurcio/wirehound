"""A story's score against a profile, with no model: embedding similarity, weights, mutes and publisher leans. Pure.

Every number here is a placeholder (IN1 page, §The rules) until the evals measure better ones."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal, final

from checked_line.line import CheckedLine, check_line
from checked_line.untrusted import UntrustedText
from contracts.ids import Host
from contracts.published import Interest, Mute, Outcome, Profile
from models.port import Vector
from primitives.result import Ok

PREFER_BONUS: Final = 0.1
"""Added to the score of a story whose lead's publisher the profile prefers."""
AVOID_PENALTY: Final = 0.2
"""Taken from the score of a story whose lead's publisher the profile avoids."""
MUTE_AT: Final = 0.6
"""Cosine similarity at or above which a story matches a mute."""
BAND: Final = 0.1
"""A score closer than this to ``keep_at`` is borderline: the judge model is asked once."""
REJUDGE_WINDOW: Final = timedelta(hours=72)
"""A profile change re-judges the stories told this recently."""


def cosine(a: Vector, b: Vector) -> float:
    """Cosine similarity, 0 when either vector is all zeros or their lengths differ."""
    if len(a) != len(b):
        return 0.0
    norms = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 0.0 if norms == 0 else sum(x * y for x, y in zip(a, b, strict=True)) / norms


@final
@dataclass(frozen=True, slots=True)
class InterestVectors:
    interest: Interest
    vectors: tuple[Vector, ...]
    """Its ``about`` first, then each exemplar."""


@final
@dataclass(frozen=True, slots=True)
class MuteVector:
    mute: Mute
    vector: Vector


@final
@dataclass(frozen=True, slots=True)
class ProfileVectors:
    """A profile version with every line it is scored by embedded."""

    profile: Profile
    interests: tuple[InterestVectors, ...]
    mutes: tuple[MuteVector, ...]


def profile_texts(profile: Profile) -> tuple[UntrustedText, ...]:
    """Every line to embed, in the order :func:`with_vectors` reads the vectors back."""
    lines = [line for interest in profile.interests for line in (interest.about, *interest.exemplars)]
    lines += [mute.about for mute in profile.mutes]
    return tuple(UntrustedText(line) for line in lines)


def with_vectors(profile: Profile, vectors: Sequence[Vector]) -> ProfileVectors:
    """``profile`` and the vectors of :func:`profile_texts`, in its order; ``ValueError`` when they are not as many."""
    if len(vectors) != len(profile_texts(profile)):
        raise ValueError("one vector for each of the profile's lines")
    rest = iter(vectors)
    interests = tuple(
        InterestVectors(interest, tuple(next(rest) for _ in range(1 + len(interest.exemplars))))
        for interest in profile.interests
    )
    mutes = tuple(MuteVector(mute, next(rest)) for mute in profile.mutes)
    return ProfileVectors(profile, interests, mutes)


type Why = Literal["no-profile", "matches", "muted", "nothing", "avoided"]


@final
@dataclass(frozen=True, slots=True)
class Scored:
    """A story's outcome before or after its borderline call, and why."""

    outcome: Outcome
    score: float
    matched: tuple[str, ...]
    """As served: interest ids, best first, when kept; the mute's id when muted; else none."""
    candidates: tuple[str, ...]
    """Each interest that matched at all, best first, whatever the outcome: a ``keep`` answer chooses among them."""
    why: Why
    label: CheckedLine | None
    """The matched interest's or mute's label, for the reason."""
    borderline: bool


NO_PROFILE: Final = Scored(
    outcome="kept", score=1.0, matched=(), candidates=(), why="no-profile", label=None, borderline=False
)
"""Before the first profile every story is kept, so a new install loses nothing."""


def score(story: Vector, publisher: Host, profile: ProfileVectors) -> Scored:
    """A mute match drops the story whatever else matches. Else the score is the best interest's weight times its
    closest line's similarity, moved by the publisher's lean and clamped to 0..1; kept at or above ``keep_at``."""
    mutes = sorted(((cosine(story, each.vector), each.mute) for each in profile.mutes), key=lambda pair: -pair[0])
    if mutes and mutes[0][0] >= MUTE_AT:
        mute = mutes[0][1]
        return Scored(
            outcome="dropped",
            score=0.0,
            matched=(mute.id,),
            candidates=(),
            why="muted",
            label=mute.label,
            borderline=False,
        )
    ranked = sorted(
        (
            (each.interest.weight * max((cosine(story, vector) for vector in each.vectors), default=0.0), each.interest)
            for each in profile.interests
        ),
        key=lambda pair: -pair[0],
    )
    candidates = tuple(interest.id for value, interest in ranked if value > 0)
    best = ranked[0][0] if ranked else 0.0
    lean = next((each.lean for each in profile.profile.publishers if each.host == publisher), None)
    moved = best + (PREFER_BONUS if lean == "prefer" else -AVOID_PENALTY if lean == "avoid" else 0.0)
    value = min(1.0, max(0.0, moved))
    keep_at = profile.profile.keep_at
    kept = value >= keep_at
    if kept:
        why: Why = "matches"
    else:
        why = "avoided" if lean == "avoid" and best >= keep_at else "nothing"
    return Scored(
        outcome="kept" if kept else "dropped",
        score=value,
        matched=candidates if kept else (),
        candidates=candidates,
        why=why,
        label=ranked[0][1].label if kept and ranked else None,
        borderline=abs(value - keep_at) < BAND,
    )


type Answer = Literal["keep", "drop"]


def settle(scored: Scored, answer: Answer, interest: str | None, profile: Profile) -> Scored:
    """A borderline score settled by the judge's answer: ``keep`` names the interest it matched (one of the profile's,
    else the embedding's best), ``drop`` matches nothing. The score stays the embedding's."""
    if answer == "drop":
        return Scored(
            outcome="dropped",
            score=scored.score,
            matched=(),
            candidates=scored.candidates,
            why="nothing",
            label=None,
            borderline=False,
        )
    named = next((each for each in profile.interests if each.id == interest), None)
    best = named or next((each for each in profile.interests if scored.candidates[:1] == (each.id,)), None)
    others = tuple(each for each in scored.candidates if best is None or each != best.id)
    matched = others if best is None else (best.id, *others)
    return Scored(
        outcome="kept",
        score=scored.score,
        matched=matched,
        candidates=scored.candidates,
        why="matches",
        label=None if best is None else best.label,
        borderline=False,
    )


_GENERIC: Final[dict[Why, str]] = {
    "no-profile": "no profile yet",
    "matches": "matches an interest",
    "muted": "muted",
    "nothing": "nothing matched closely enough",
    "avoided": "from a publisher you avoid",
}


def reason(scored: Scored) -> CheckedLine:
    """wirehound's own words, never a model's: ``matches <label>``, ``muted: <label>`` or a fixed line. A label too long
    to fit in one checked line is left out."""
    generic = _line(_GENERIC[scored.why])
    if scored.label is None or scored.why not in ("matches", "muted"):
        return generic
    named = f"matches {scored.label}" if scored.why == "matches" else f"muted: {scored.label}"
    match check_line(UntrustedText(named)):
        case Ok(value=line):
            return line
        case _:
            return generic


def _line(text: str) -> CheckedLine:
    match check_line(UntrustedText(text)):
        case Ok(value=line):
            return line
        case refused:
            raise AssertionError(f"a fixed reason is a checked line: {text} ({refused})")
