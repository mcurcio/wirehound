"""The versions a title names. Plain code, so two versions stay two pieces of news before any model is asked.

Only what cannot be anything but a version counts. ``3.14``, ``Firefox 146``, a magnitude, a score and a price look
alike, so telling them apart is the judge's work."""

import re
from collections.abc import Sequence, Set
from typing import Final, NewType

from checked_line.untrusted import UntrustedText
from contracts.internal.events import ItemEvidence
from story_desk.domain.titles import titles_since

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

    One that other letters run into is not recognised (``go1.24.1``, ``n7.1.1``), and a suffix after a space is not seen
    (``10.11.0 RC8``): the judge tells those apart. A date (``10.12.2026``) and a network address have the form too and
    count. Two titles with different ones are then told apart, which at worst tells one piece of news twice, the second
    time as a development of the first."""
    return frozenset(Version(found.lower()) for found in _NAMED.findall(title.untrusted_str()))


def titles_of(evidence: ItemEvidence) -> tuple[frozenset[Version], ...]:
    """The versions each title of an item names, its page's and every source's: what a story it comes into keeps."""
    return tuple(versions_named(title) for _, title in titles_since(evidence))


def told_apart(story: Sequence[Set[Version]], arrived: ItemEvidence, *, held_at: int | None = None) -> bool:
    """Whether what has arrived cannot be ``story``'s news, the story given by the versions each title in it names."""
    return bool(titles_telling(story, arrived, held_at=held_at))


def titles_telling(
    story: Sequence[Set[Version]], arrived: ItemEvidence, *, held_at: int | None = None
) -> tuple[UntrustedText, ...]:
    """The titles that tell what has arrived apart from ``story``, the newest first: each names versions that no title
    of the story does, and shares none with one of them.

    Title by title, never the versions of several titles in one set, and one such title of the story is enough. A story
    of ``1.2.304`` that a title naming both ``1.2.304`` and ``1.2.305`` has joined is still not ``1.2.305``'s.

    Not all of an item's titles speak for it: some lag behind, like a page its source has moved on from, or a source
    that no longer lists the address. To a story of others the newest that name a version speak. To the one that holds
    the item's last text, at the revision ``held_at``, every title newer than that speaks: a revision that was never
    handled can have brought the news. And versions the story has a title of already are no news to it, so an item is
    never told apart from the story it is in, even when its own titles disagree."""
    named = [(since, title, versions) for since, title in titles_since(arrived) if (versions := versions_named(title))]
    first = held_at + 1 if held_at is not None else max((since for since, _, _ in named), default=0)
    return tuple(
        title
        for since, title, versions in named
        if since >= first and versions not in story and any(held and held.isdisjoint(versions) for held in story)
    )
