"""Which entries of a read become items, and what each item's evidence fetch is."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Final, Literal, final
from urllib.parse import urlsplit

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText, storable
from contracts.ids import Host, ItemId, Url
from contracts.internal.events import ArticleTarget, ReadmeTarget
from contracts.internal.fetch import Entry, GitHubRepo
from contracts.versions import told_apart, versions_named
from primitives.result import Err, Ok, Result
from sourcing.domain.sources import SourceConfig

type EntryRefusal = Literal["no-link", "link-refused", "aggregator-link", "not-a-repo", "over-limit"]
"""Counted per source, never an event."""

MAX_ENTRIES_PER_READ: Final = 500
"""Entries of one read that are looked at (placeholder; a list page has about 25, a feed seldom over 100): each costs a
check, and the ones accepted writes in the read's one transaction and a fetch of their own, and the page's author
chooses how many there are."""


@final
@dataclass(frozen=True, slots=True)
class AcceptedEntry:
    item_id: ItemId
    link: CheckedLink
    publisher: Host
    title: UntrustedText
    excerpt: UntrustedText | None
    published_at: datetime | None


@final
@dataclass(frozen=True, slots=True)
class SightingPlan:
    """A read's entries split into items (page order, first of duplicates kept) and refusal counts."""

    accepted: tuple[AcceptedEntry, ...]
    refused: Mapping[EntryRefusal, int]


def plan_sightings(source: SourceConfig, entries: Sequence[Entry]) -> SightingPlan:
    """Apply ``check_link`` and the source's link rule to every entry; those past :data:`MAX_ENTRIES_PER_READ` are
    refused ``over-limit`` unseen."""
    accepted: dict[ItemId, AcceptedEntry] = {}
    refused: Counter[EntryRefusal] = Counter()
    if len(entries) > MAX_ENTRIES_PER_READ:
        refused["over-limit"] = len(entries) - MAX_ENTRIES_PER_READ
    for entry in entries[:MAX_ENTRIES_PER_READ]:
        match _link_of(source, entry):
            case Err(error=refusal):
                refused[refusal] += 1
            case Ok(value=link):
                item_id = item_id_of(link)
                if item_id in accepted:
                    continue
                accepted[item_id] = AcceptedEntry(
                    item_id=item_id,
                    link=link,
                    publisher=publisher_of(link),
                    title=kept_text(entry.title, max_bytes=MAX_TITLE_BYTES),
                    excerpt=None if entry.excerpt is None else kept_text(entry.excerpt, max_bytes=MAX_EXCERPT_BYTES),
                    published_at=entry.published_at,
                )
    return SightingPlan(accepted=tuple(accepted.values()), refused=dict(refused))


def _link_of(source: SourceConfig, entry: Entry) -> Result[CheckedLink, EntryRefusal]:
    """The link the entry's item keeps, by the source's rule."""
    if entry.link is None:
        return Err("no-link")
    match check_link(entry.link):
        case Err():
            return Err("link-refused")
        case Ok(value=link):
            if source.link == "linked-article" and publisher_of(link) == _host_of(source.url):
                return Err("aggregator-link")
            if source.link == "repo" and _repo_of(link) is None:
                return Err("not-a-repo")
            return Ok(link)


def item_id_of(link: CheckedLink) -> ItemId:
    """Hex SHA-256 of the checked link's text."""
    return ItemId(sha256(link.encode()).hexdigest())


def publisher_of(link: CheckedLink) -> Host:
    """The link's host, lower-case, ``www.`` stripped."""
    return _host_of(link)


def _host_of(url: str) -> Host:
    return Host((urlsplit(url).hostname or "").removeprefix("www."))


_REPO: Final = re.compile(r"https://github\.com/(?P<owner>[A-Za-z0-9][A-Za-z0-9_-]*)/(?P<name>[A-Za-z0-9._-]+)")


def _repo_of(link: CheckedLink) -> GitHubRepo | None:
    """The repository whose own page ``link`` is; ``None`` for any other page, a page inside a repository included."""
    match = _REPO.fullmatch(link)
    return None if match is None else GitHubRepo(owner=match["owner"], name=match["name"])


def evidence_target(source: SourceConfig, link: CheckedLink) -> ArticleTarget | ReadmeTarget:
    """``readme`` for the ``repo`` rule, else ``article`` (also for an item kept before its source took that rule)."""
    repo = _repo_of(link) if source.link == "repo" else None
    return ArticleTarget(url=Url(link)) if repo is None else ReadmeTarget(repo=repo)


MAX_TEXT_BYTES: Final = 256 * 1024
"""``ItemEvidence.text``'s cap (placeholder), in UTF-8: below the broker's message limit."""
MAX_TITLE_BYTES: Final = 4 * 1024
"""A title's, the page's and the source's own: each travels with other text."""
MAX_EXCERPT_BYTES: Final = 2 * 1024
"""``ItemSeen.excerpt``'s: one reply can carry :data:`MAX_ENTRIES_PER_READ` of them."""


def kept_text(text: UntrustedText, *, max_bytes: int) -> UntrustedText:
    """Outside text as evidence holds it: without characters no text has, cut to ``max_bytes`` at a character."""
    return UntrustedText(storable(text.untrusted_str()).encode()[:max_bytes].decode(errors="ignore"))


@final
@dataclass(frozen=True, slots=True)
class HeldEvidence:
    """What is held of an item's evidence, as far as the next revision depends on it."""

    revision: int
    title: UntrustedText
    text: UntrustedText
    readable: bool


def revision_of(title: UntrustedText, text: UntrustedText, *, readable: bool, held: HeldEvidence | None) -> int | None:
    """The ``ItemEvidence.revision`` of what a fetch found, or ``None`` when the address says nothing new.

    The first of an address is 1, read or not. After that a page that was read is compared whole, title and text. One
    that could not be read changes nothing, unless its title names another version: an unreadable page's title is often
    its sign-in wall's, and only a version says by itself that something new is there."""
    if held is None:
        return 1
    if readable:
        new = not held.readable or (title, text) != (held.title, held.text)
    else:
        new = told_apart(versions_named(title), versions_named(held.title))
    return held.revision + 1 if new else None
