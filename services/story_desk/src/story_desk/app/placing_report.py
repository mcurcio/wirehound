"""What ``placing-report`` prints: what the judge was asked for in the placements recorded, and how many of them
``STORY_DESK_JOIN_DISTANCE`` would have joined without it. Read from the records: no model is asked."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final, Literal, final

_STEPS: Final = tuple(step / 100 for step in range(1, 36))
"""The distances tabled, up to the finder's default ``max_distance``."""


@final
@dataclass(frozen=True, slots=True)
class Placed:
    """One placement of the log."""

    day: date
    outcome: Literal["joined", "founded"]
    offered: int
    """How many stories it was offered."""
    distance: float | None
    """From the one story it was offered. ``None`` with none or several, and where it can no longer be measured: the
    item has changed since, or this reading gives that story its words, so that the story's vector is its own."""
    judged: bool


def report(placed: Sequence[Placed]) -> str:
    """In order: how many placements, over which days; how many were founded and joined by the number of stories
    offered; then, of those offered one story, for each distance how many lie within it and how many of these the judge
    founded instead: the wrong joins that distance would have made, by the judge's own word. Distances at which
    nothing changes are left out."""
    judged = [each for each in placed if each.judged]
    if not judged:
        return "no placement the judge was asked for"
    days = sorted({each.day for each in judged})
    counted = Counter((min(each.offered, 2), each.outcome) for each in judged)
    lone = [each for each in judged if each.offered == 1]
    measured = [(each.distance, each.outcome) for each in lone if each.distance is not None]
    lines = [
        f"{len(judged)} placements the judge was asked for, {days[0]} to {days[-1]}, on {len(days)} days; "
        f"{len(placed) - len(judged)} joined without it",
        "",
        "stories offered  founded  joined",
        *(
            f"{name:15}  {counted[offered, 'founded']:7}  {counted[offered, 'joined']:6}"
            for offered, name in enumerate(("none", "one", "more"))
        ),
        "",
        f"one story offered: {len(measured)} of {len(lone)} measured",
        "distance  within  founded by the judge",
    ]
    before = 0
    for step in _STEPS:
        within = [outcome for distance, outcome in measured if distance <= step]
        if len(within) != before:
            lines.append(f"{step:8.2f}  {len(within):6}  {within.count('founded'):20}")
            before = len(within)
    return "\n".join(lines)
