"""The versions a title names. A title naming another version says something new, whatever else stayed the same:
Sourcing counts it (``ItemEvidence.revision``), and Story desk never makes one story of two versions. Plain code, so it
holds before any model is asked; one definition, so the two cannot disagree on what a version is."""

import re
from collections.abc import Set
from typing import Final, NewType

from checked_line.untrusted import UntrustedText

Version = NewType("Version", tuple[int, ...])
"""A version's numbers, most significant first: ``1.2.305`` is ``(1, 2, 305)``."""

_NUMBER: Final = r"[0-9]{1,9}"
_NAMED: Final = re.compile(
    rf"""
    (?<![0-9A-Za-z./$€£¥]) (?<![$€£¥]\s) (?<![0-9],)
    (?:
        [vV] (?P<marked>{_NUMBER}(?:\.{_NUMBER})+)
      | v (?P<single>{_NUMBER})
      | (?P<plain>{_NUMBER}(?:\.{_NUMBER})+)
    )
    (?:
        [-+~][0-9A-Za-z][0-9A-Za-z.+-]*
      | [._]?(?:alpha|beta|preview|pre|post|dev|rc)[._]?[0-9]*
      | [ab][0-9]+
      | \.x
      | (?<=\.[0-9])[a-z] | (?<=\.[0-9][0-9])[a-z]
    )?
    (?![0-9A-Za-z]|\.[0-9A-Za-z])
    """,
    re.VERBOSE,
)
_MEASURED: Final = re.compile(
    r"""
    [\s-]? (?: [%€£¥$°]
      | (?: per\s?cent | thousand | million | billion | trillion | bn | mn | [kmbx]
          | dollars? | euros? | pounds? | usd | eur | gbp
          | [kmgtp]i?b(?:ps|/s)? | [kmg]?hz | [kmgt]?wh? | mah
          | [mck]?m | inch(?:es)? | f(?:ee|oo)?t | miles? | mph | k?g | lbs? | oz
          | ms | seconds? | minutes? | hours? | days? | weeks? | months? | years? | [ap]m
        ) (?![0-9A-Za-z]) )
    """,
    re.VERBOSE | re.IGNORECASE,
)
"""Behind a number: a share, an amount, a measure or a time of day."""


def versions_named(title: UntrustedText) -> frozenset[Version]:
    """Every version ``title`` names: numbers joined by dots, two or more (``1.2``, ``v1.2.305``, ``2026.1.0``), or one
    number behind a ``v`` (``v5``). A suffix (``-rc.1``, ``b2``) belongs to the version but is not compared. Not a
    version: an amount of money, a share, two numbers with a unit or a scale behind them (``1.5 billion``,
    ``2.4 GHz``), a date with its year last, a network address, part of a host name."""
    text = title.untrusted_str()
    found: set[Version] = set()
    for match in _NAMED.finditer(text):
        kind = match.lastgroup or "plain"
        numbers = Version(tuple(int(number) for number in match[kind].split(".")))
        if kind != "plain" or not _something_else(numbers, text[match.end(kind) : match.end(kind) + 16]):
            found.add(numbers)
    return frozenset(found)


def _something_else(numbers: Version, behind: str) -> bool:
    """Whether bare numbers joined by dots are a measure, a date or an address."""
    match numbers:
        case (_, _):
            return _MEASURED.match(behind) is not None
        case (day, month, year):
            return day <= 31 and month <= 31 and 1900 <= year < 2100
        case (_, _, _, _):
            return max(numbers) <= 255
        case _:
            return False


def told_apart(one: Set[Version], other: Set[Version]) -> bool:
    """Whether two titles, by the versions they name, cannot be the same news: both name one, and no version of one
    agrees with any of the other. Two versions agree when the shorter begins the longer (``1.2`` and ``1.2.305``): then
    a judge decides. Compare titles one by one, never the versions of several titles together: next to ``1.2``,
    ``1.2.304`` would pass for ``1.2.305``."""
    return bool(one and other) and not any(_agree(mine, theirs) for mine in one for theirs in other)


def _agree(one: Version, other: Version) -> bool:
    shared = min(len(one), len(other))
    return one[:shared] == other[:shared]
