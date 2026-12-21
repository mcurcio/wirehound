"""What the digest model may answer for one chunk, and the program's checks that turn an answer into a ``Fact`` or
drop it. Pure.

Both checks run before the entailment call, so the verifier never reads a line that one of them refuses:

- **code checks**: every passage named is one of the chunk's; a quote is an exact substring of a passage it names (and
  no longer than the page's ``max-snippet``); every figure's value is written in a passage it names, as a number;
- **the line filter**: the fact's line, its source and each figure's measure pass ``check_line`` after ``pruned``.

A fact that fails any of them is dropped, never mended."""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from checked_line.line import CheckedLine, check_line
from checked_line.pruning import pruned
from checked_line.untrusted import UntrustedText
from contracts.published import Fact, Figure, PreviewRules
from digest_desk.domain.chunks import Chunk
from primitives.result import Err, Ok, Result

MAX_FACTS: Final = 24
"""Facts one chunk keeps at most, in the order the model gave them (placeholder)."""

KINDS: Final = frozenset({"event", "figure", "quote", "statement", "background", "correction"})
STANCES: Final = frozenset({"asserted", "attributed", "denied", "speculative", "opinion"})
QUALIFIERS: Final = frozenset({"exactly", "about", "at-least", "at-most"})

UNPLACED: Final = "f0"
"""The id of a fact not yet given its own (``digest.with_ids``)."""

type Refusal = Literal["passages", "quote", "figure", "line", "source", "measure", "unit"]

_VALUE: Final = re.compile(r"^v?(\d+(?:\.\d+){0,3})$")
"""A figure's value: a number with at most one decimal point, or a version string (``2.4.0``, ``v3.1``)."""
_GROUPED: Final = re.compile(r"(?<=\d)[,\u00a0\u202f'](?=\d{3})")
"""A thousands separator between digits: ``12,000`` is ``12000``."""
_UNIT: Final = re.compile(r"^(?:[^\W\d_]+(?:[ /][^\W\d_]+)*|[%$€£¥°])$")
"""A unit is words of letters (``km/h``, ``per cent``), or one symbol; at most 16 characters."""


class FigureAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    measure: UntrustedText
    value: UntrustedText
    unit: UntrustedText | None
    qualifier: UntrustedText | None


class FactAnswer(BaseModel):
    """One fact as the model states it. ``passages``: positions in the chunk as shown, the first is 1."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line: UntrustedText
    kind: UntrustedText
    stance: UntrustedText
    attributed_to: UntrustedText | None
    as_of: UntrustedText | None
    figures: tuple[FigureAnswer, ...]
    passages: tuple[int, ...]
    quote: UntrustedText | None


class DigestAnswer(BaseModel):
    """The digest model's structured output for one chunk: untrusted until :func:`checked` passes each fact."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    facts: tuple[FactAnswer, ...]


def checked(answer: FactAnswer, chunk: Chunk, *, rules: PreviewRules, lang: str | None) -> Result[Fact, Refusal]:
    """``answer`` as a fact of ``chunk`` whose ``passages`` count within the chunk from 0 (``digest.placed`` makes them
    the body's), with id :data:`UNPLACED`; or the first check it fails."""
    offsets = tuple(dict.fromkeys(number - 1 for number in answer.passages))
    if not offsets or any(not 0 <= offset < len(chunk.texts) for offset in offsets):
        return Err("passages")
    named = tuple(chunk.texts[offset].untrusted_str() for offset in offsets)
    line = _line(answer.line)
    if line is None:
        return Err("line")
    kind = _known(answer.kind, KINDS, "statement")
    quote = _quote(answer.quote, named, rules) if kind == "quote" else None
    if kind == "quote" and quote is None:
        return Err("quote")
    source = None if answer.attributed_to is None else _line(answer.attributed_to)
    if answer.attributed_to is not None and answer.attributed_to.untrusted_str().strip() and source is None:
        return Err("source")
    figures: list[Figure] = []
    for each in answer.figures:
        match _figure(each, named):
            case Ok(value=figure):
                figures.append(figure)
            case Err() as refused:
                return refused
    return Ok(
        Fact(
            id=UNPLACED,
            line=line,
            kind=kind,
            stance=_known(answer.stance, STANCES, "attributed"),
            attributed_to=source,
            as_of=_instant(answer.as_of),
            figures=tuple(figures),
            passages=offsets,
            quote=quote,
            language=lang if lang is not None and _LANGUAGE.match(lang) else None,
        )
    )


_LANGUAGE: Final = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{1,8})*$")


def _line(raw: UntrustedText) -> CheckedLine | None:
    match check_line(pruned(raw)):
        case Ok(value=line):
            return line
        case Err():
            return None


def _known(raw: UntrustedText, known: frozenset[str], otherwise: str) -> str:
    said = raw.untrusted_str().strip().lower()
    return said if said in known else otherwise


def _quote(raw: UntrustedText | None, named: Sequence[str], rules: PreviewRules) -> UntrustedText | None:
    """The quote, when it is word for word in a passage named and the page lets that much be quoted."""
    if raw is None or not (said := raw.untrusted_str().strip()):
        return None
    if rules.max_snippet is not None and rules.max_snippet >= 0 and len(said) > rules.max_snippet:
        return None
    return UntrustedText(said) if any(said in passage for passage in named) else None


def _figure(answer: FigureAnswer, named: Sequence[str]) -> Result[Figure, Refusal]:
    measure = _line(answer.measure)
    if measure is None:
        return Err("measure")
    found = _VALUE.match(_GROUPED.sub("", answer.value.untrusted_str().strip()))
    if found is None or not any(_states(found[1], passage) for passage in named):
        return Err("figure")
    unit = None if answer.unit is None else answer.unit.untrusted_str().strip() or None
    if unit is not None and (len(unit) > 16 or not _UNIT.match(unit)):
        return Err("unit")
    return Ok(
        Figure(
            measure=measure,
            value=found[1],
            unit=unit,
            qualifier=_known(answer.qualifier or UntrustedText(""), QUALIFIERS, "about"),
        )
    )


def _states(value: str, passage: str) -> bool:
    """Whether ``passage`` writes ``value`` as a whole number (``12`` is not in ``120`` nor in ``1.12``)."""
    return re.search(rf"(?<![\d.]){re.escape(value)}(?!\d|\.\d)", _GROUPED.sub("", passage)) is not None


def _instant(raw: UntrustedText | None) -> datetime | None:
    """An ISO 8601 date or time; a date alone, or a time with no offset, is taken as UTC. Anything else: ``None``."""
    if raw is None:
        return None
    try:
        when = datetime.fromisoformat(raw.untrusted_str().strip())
    except ValueError:
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)
