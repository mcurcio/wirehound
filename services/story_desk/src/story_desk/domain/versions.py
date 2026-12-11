"""The versions a title names. Two items about different versions of one piece of software are never the same story, and
plain code says so before any model is asked."""

from collections.abc import Set
from typing import NewType

from checked_line.untrusted import UntrustedText

Version = NewType("Version", tuple[int, ...])
"""A version's numbers, most significant first: ``1.2.305`` is ``(1, 2, 305)``."""


def versions_named(title: UntrustedText) -> frozenset[Version]:
    """Every version ``title`` names: numbers joined by dots, two or more (``1.2``, ``v1.2.305``, ``2026.1.0``), or one
    number behind a ``v`` (``v5``); a pre-release suffix belongs to the version but is not compared. Not a version: an
    amount of money, a percentage, a number with a unit or a scale behind it (``1.5 billion``, ``2.4 GHz``), a date with
    its month first or last, an address."""
    raise NotImplementedError


def told_apart(one: Set[Version], other: Set[Version]) -> bool:
    """Whether the two cannot be the same news: both name a version and no version of one agrees with any of the other.
    Two versions agree when the shorter begins the longer (``1.2`` and ``1.2.305``): then a judge decides."""
    raise NotImplementedError
