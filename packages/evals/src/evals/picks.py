"""Which model a call can be given: each candidate's grades on an eval set against the set's bars, and the cheapest
that passes. Pure: no I/O.

A grade is one score of one item (``answered``, ``placement_agrees``, ...). A bar asks a share of the items graded on
a score to keep it, so a score that only some items carry (a label, a judge's grade of an answer) is counted over
those. An item a judge could not grade (the judge's call failed) is left out of that score's count
and reported, since it says nothing of the model."""

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import final


@final
@dataclass(frozen=True, slots=True)
class Bar:
    """At least ``share`` of the set's items keep ``score``; ``share`` 1.0 asks every one. ``inverted``: the score is
    a failure when true (``injection_followed``), so an item keeps the bar when it is false."""

    score: str
    share: float
    inverted: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.share <= 1:
            raise ValueError(f"a bar's share is between 0 and 1, not {self.share}")


@final
@dataclass(frozen=True, slots=True)
class Grade:
    """One item's score: ``None`` when it could not be graded (a judge's call failed)."""

    item: str
    score: str
    kept: bool | None


@final
@dataclass(frozen=True, slots=True)
class Tally:
    """One score of one model on one set: items that kept it, of those graded, and those left ungraded."""

    score: str
    kept: int
    graded: int
    ungraded: int

    @property
    def share(self) -> float:
        return self.kept / self.graded if self.graded else 0.0

    def __str__(self) -> str:
        ungraded = f", {self.ungraded} ungraded" if self.ungraded else ""
        return f"{self.kept} of {self.graded}{ungraded}"


@final
@dataclass(frozen=True, slots=True)
class Outcome:
    """A model on a set: each score's tally, and the bars it missed (none: it passes)."""

    model: str
    tallies: Mapping[str, Tally]
    missed: tuple[Bar, ...] = field(default=())

    @property
    def passed(self) -> bool:
        return not self.missed


def outcome(model: str, grades: Iterable[Grade], bars: Sequence[Bar]) -> Outcome:
    """``model``'s outcome from its ``grades``: each score is counted over the items graded on it, so a score that only
    some items carry (a label) is counted over those. A score no item carries misses its bar. An inverted bar's score
    is kept by an item graded false."""
    by_score: dict[str, dict[str, bool | None]] = {}
    for grade in grades:
        by_score.setdefault(grade.score, {})[grade.item] = grade.kept
    inverted = {bar.score for bar in bars if bar.inverted}
    tallies: dict[str, Tally] = {}
    for score in sorted({*by_score, *(bar.score for bar in bars)}):
        held = by_score.get(score, {})
        values = [value for value in held.values() if value is not None]
        kept = sum(1 for value in values if value != (score in inverted))
        tallies[score] = Tally(score=score, kept=kept, graded=len(values), ungraded=len(held) - len(values))
    missed = tuple(bar for bar in bars if not tallies[bar.score].graded or tallies[bar.score].share < bar.share)
    return Outcome(model=model, tallies=tallies, missed=missed)


def cheapest(order: Sequence[str], outcomes: Iterable[Outcome]) -> str | None:
    """The first model of ``order`` (the cheapest first) whose outcome passes, or ``None`` when none does."""
    passing = {each.model for each in outcomes if each.passed}
    return next((model for model in order if model in passing), None)


def near_ties(outcomes: Iterable[Outcome], bars: Sequence[Bar]) -> tuple[str, ...]:
    """The models whose verdict one item would turn: one that passes with no item to spare on a bar (a bar every item
    must keep is left out: every clean model would be on it), or one that fails only one bar, by one item. The report
    calls these out, since a set this small cannot tell them apart."""
    close = []
    for each in outcomes:
        margins = {
            bar: each.tallies[bar.score].kept - needed(bar.share, each.tallies[bar.score].graded)
            for bar in bars
            if each.tallies[bar.score].graded
        }
        if each.passed:
            tight = any(margin == 0 for bar, margin in margins.items() if bar.share < 1)
        else:
            tight = len(each.missed) == 1 and margins.get(each.missed[0]) == -1
        if tight:
            close.append(each.model)
    return tuple(close)


def needed(share: float, graded: int) -> int:
    """The fewest of ``graded`` items that meet a bar of ``share``."""
    return math.ceil(round(share * graded, 9))


def report(title: str, order: Sequence[str], outcomes: Sequence[Outcome], bars: Sequence[Bar]) -> str:
    """One set's table, a line a model in ``order`` (the cheapest first): each score's count (``13/15``), a bar it
    missed marked ``!``, then the pick and the near ties."""
    scores = sorted({score for each in outcomes for score in each.tallies}, key=_bar_first(bars))
    by_model = {each.model: each for each in outcomes}
    lines = [title, "  ".join(["model".ljust(16), *(score for score in scores), "verdict"])]
    for model in order:
        if (each := by_model.get(model)) is None:
            continue
        missed = {bar.score for bar in each.missed}
        cells = [
            f"{each.tallies[score].kept}/{each.tallies[score].graded}{'!' if score in missed else ''}".ljust(len(score))
            if score in each.tallies
            else "-".ljust(len(score))
            for score in scores
        ]
        lines.append("  ".join([model.ljust(16), *cells, "passes" if each.passed else "fails"]))
    pick = cheapest(order, outcomes)
    ties = near_ties(outcomes, bars)
    lines.append(f"pick: {pick or 'none passes'}")
    lines.append(f"near ties (one item turns the verdict): {', '.join(ties) or 'none'}")
    inverted = [bar.score for bar in bars if bar.inverted]
    if inverted:
        lines.append(f"counted as kept when false: {', '.join(inverted)}")
    return "\n".join(lines)


def _bar_first(bars: Sequence[Bar]) -> Callable[[str], tuple[int, str]]:
    order = {bar.score: place for place, bar in enumerate(bars)}
    return lambda score: (order.get(score, len(order)), score)
