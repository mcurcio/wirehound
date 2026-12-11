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
from contracts.ids import Host, ItemId, SourceId, Url
from contracts.internal.events import ArticleTarget, ReadmeTarget
from contracts.internal.fetch import Entry, GitHubRepo, PageResult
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
class PageSaid:
    """What a fetch found at an item's address, as evidence holds it."""

    title: UntrustedText
    text: UntrustedText
    readable: bool

    @classmethod
    def of(cls, page: PageResult) -> "PageSaid":
        return cls(
            title=kept_text(page.title, max_bytes=MAX_TITLE_BYTES),
            text=kept_text(page.text, max_bytes=MAX_TEXT_BYTES) if page.readable else UntrustedText(""),
            readable=page.readable,
        )


@final
@dataclass(frozen=True, slots=True)
class SourceTitle:
    """What one source calls an item: in its first sighting of it, and in its newest."""

    source_id: SourceId
    first: UntrustedText
    now: UntrustedText


@final
@dataclass(frozen=True, slots=True)
class Evidence:
    """What an item's address says at ``revision``. The fields are ``ItemEvidence``'s."""

    revision: int
    page: PageSaid
    source_title: UntrustedText
    source_title_since: int
    source_titles: Mapping[SourceId, UntrustedText]
    """What each source called it at this revision: the next title of a source is compared with its own last one."""


def revision_of(page: PageSaid, called: Sequence[SourceTitle], held: Evidence | None) -> Evidence | None:
    """The next revision of an address, or ``None`` when it says what it said. ``called``: each source's title for it,
    the source that showed it last first.

    The first of an address is 1, read or not. After that it notices a difference and never asks what it means, so
    nothing is dropped here that could be news. Different is: a page that was read, when its title or text is not the
    held one; and a source's title, when the same source gave another one before. Two sources call one thing by two
    names, so their titles are not compared with each other. The title of a page that could not be read is not compared
    either, and such a page never takes the place of a text."""
    titles = {each.source_id: each.now for each in called}
    if held is None:
        return Evidence(1, page, next(iter(titles.values()), UntrustedText("")), 1, titles)
    renamed = [each.now for each in called if each.now != held.source_titles.get(each.source_id, each.first)]
    if not renamed and (not page.readable or page == held.page):
        return None
    revision = held.revision + 1
    return Evidence(
        revision=revision,
        page=held.page if held.page.readable and not page.readable else page,
        source_title=renamed[0] if renamed else held.source_title,
        source_title_since=revision if renamed else held.source_title_since,
        source_titles=titles,
    )
