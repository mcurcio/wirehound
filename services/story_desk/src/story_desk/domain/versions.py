"""The versions a title names. Plain code, so two versions stay two pieces of news before any model is asked.

Only what cannot be anything but a version counts. ``3.14``, ``Firefox 146``, a magnitude, a score and a price look
alike, so telling them apart is the judge's work."""

import re
from collections.abc import Sequence, Set
from typing import Final, NewType

from checked_line.untrusted import UntrustedText
from contracts.internal.events import ItemEvidence

Version = NewType("Version", str)
"""As the title writes it, suffix included, in lower case and without its ``v``: ``1.2.305``, ``3.15.0rc2``."""

_NAMED: Final = re.compile(
    r"""(?<![0-9A-Za-z.])
    (?: [vV](?=[0-9]+\.[0-9]) | (?=[0-9]+\.[0-9]+\.[0-9]) )
    ( [0-9]+ (?:\.[0-9]+)+ [0-9A-Za-z]* (?:[-+~._][0-9A-Za-z]+)* )""",
    re.VERBOSE,
)


def versions_named(title: UntrustedText) -> frozenset[Version]:
    """Every version ``title`` names: three or more numbers joined by dots, or a ``v`` directly before two or more. What
    is joined to it belongs to it (``rc2``, ``-beta.1``, the letter of ``1.1.1w``).

    A date (``10.12.2026``) and a network address have that form too and count. Two titles with different ones are then
    told apart, which at worst tells one piece of news twice, the second time as a development of the first."""
    return frozenset(Version(found.lower()) for found in _NAMED.findall(title.untrusted_str()))


def titles_of(evidence: ItemEvidence) -> tuple[frozenset[Version], ...]:
    """The versions each title of an item names: its source's, and its page's own."""
    return versions_named(evidence.source_title), versions_named(evidence.title)


def told_apart(some: Sequence[Set[Version]], others: Sequence[Set[Version]]) -> bool:
    """Whether two things cannot be the same news, each given by the versions its titles name, a set per title: a title
    of the one and a title of the other both name versions, and share none.

    Title by title, never the versions of several titles in one set, and one such pair is enough. A story of
    ``1.2.304`` that a title naming both ``1.2.304`` and ``1.2.305`` has joined is still not ``1.2.305``'s."""
    return any(one and other and one.isdisjoint(other) for one in some for other in others)
