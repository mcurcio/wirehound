"""Which entries of a read become items, and what each item's evidence fetch is."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Final, Literal, final
from urllib.parse import urlsplit

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText, storable
from contracts.ids import Host, ItemId, SourceId, Url
from contracts.internal.events import ArticleTarget, ReadmeTarget, SourceTitle
from contracts.internal.fetch import Entry, GitHubRepo, PageResult, PreviewRefusal
from primitives.result import Err, Ok, Result
from sourcing.domain.sources import SourceConfig

type EntryRefusal = Literal[
    "no-link", "link-refused", "aggregator-link", "not-a-repo", "over-limit", "repeated", "too-old"
]
"""Counted per source, never an event, and not stored as seen: another source that shows the same thing may be the first
to. ``no-link``: it has none, or only the source's own address. ``aggregator-link``: its text has no link that leaves
the source's host. ``repeated``: an entry before it in the read has the same address, so whatever else this one says is
dropped."""

MAX_ENTRIES_PER_READ: Final = 500
"""Entries of one read that are looked at, those that are too old aside (placeholder; a list page has about 25, a feed
seldom over 100): each costs a check, and the ones accepted writes in the read's one transaction and a fetch of their
own, and the page's author chooses how many there are."""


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


def plan_sightings(source: SourceConfig, entries: Sequence[Entry], *, read_from: Url, now: datetime) -> SightingPlan:
    """Apply the source's ``max_age_days`` to every entry (one without a date passes), then ``check_link`` and the
    source's link rule to the first :data:`MAX_ENTRIES_PER_READ` that are left; those past it are refused ``over-limit``
    unseen. The age goes first, or the news of a feed that lists its oldest first would be what is past the limit.
    ``read_from``: the address the read was answered at, after its redirects."""
    accepted: dict[ItemId, AcceptedEntry] = {}
    refused: Counter[EntryRefusal] = Counter()
    recent = [entry for entry in entries if not _too_old(source, entry, now)]
    if len(recent) < len(entries):
        refused["too-old"] = len(entries) - len(recent)
    if len(recent) > MAX_ENTRIES_PER_READ:
        refused["over-limit"] = len(recent) - MAX_ENTRIES_PER_READ
    own = {_place(source.url), _place(read_from)}
    for entry in recent[:MAX_ENTRIES_PER_READ]:
        match _link_of(source, entry):
            case Err(error=refusal):
                refused[refusal] += 1
            case Ok(value=link) if _place(link) in own:
                refused["no-link"] += 1
            case Ok(value=link):
                item_id = item_id_of(link)
                if item_id in accepted:
                    refused["repeated"] += 1
                    continue
                accepted[item_id] = AcceptedEntry(
                    item_id=item_id,
                    link=link,
                    publisher=publisher_of(link),
                    title=UntrustedText(kept_text(entry.title, max_bytes=MAX_TITLE_BYTES).untrusted_str().strip()),
                    excerpt=None if entry.excerpt is None else kept_text(entry.excerpt, max_bytes=MAX_EXCERPT_BYTES),
                    published_at=entry.published_at,
                )
    return SightingPlan(accepted=tuple(accepted.values()), refused=dict(refused))


def _too_old(source: SourceConfig, entry: Entry, now: datetime) -> bool:
    return entry.published_at is not None and (
        (now - entry.published_at).total_seconds() > source.max_age_days * _SECONDS_PER_DAY
    )


_SECONDS_PER_DAY: Final = 24 * 60 * 60


def _link_of(source: SourceConfig, entry: Entry) -> Result[CheckedLink, EntryRefusal]:
    """The link the entry's item keeps, by the source's rule."""
    by_headline = source.link == "headline-link"
    found = entry.headline_link if by_headline else entry.link
    if found is None:
        return Err("aggregator-link" if by_headline else "no-link")
    match check_link(found):
        case Err():
            return Err("link-refused")
        case Ok(value=link):
            if by_headline and publisher_of(link) == _host_of(source.url):
                return Err("aggregator-link")  # the feed answers from another host than the list names
            if source.link == "repo" and _repo_of(link) is None:
                return Err("not-a-repo")
            return Ok(link)


def _place(url: str) -> str:
    """Host, path and query, as ``check_link`` writes them. An entry at its source's own names no page of its own, and
    the address can be private: one with a reader's token in it must never be told."""
    parts = urlsplit(url)
    bare = parts._replace(scheme="https", netloc=parts.hostname or "", fragment="").geturl()
    checked = check_link(bare)
    return checked.value if isinstance(checked, Ok) else bare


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


def evidence_target(link: CheckedLink) -> ArticleTarget | ReadmeTarget:
    """``readme`` for a repository's own page, else ``article``. The address alone decides: were it the source that
    shows it, a page that two sources show would say something different each time the other one brings it back."""
    repo = _repo_of(link)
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
    """What a fetch found at an item's address, as evidence holds it. Two are the same when their title, text and
    ``readable`` are: the picture and the refusals ride with the reading that brought the text, and make no revision of
    their own (a picture whose address alone changed is a CDN's size variant)."""

    title: UntrustedText
    text: UntrustedText
    readable: bool
    image: CheckedLink | None = field(default=None, compare=False)
    """The preview picture the page declared (``PageResult.image``), checked as every link is."""
    refuses: tuple[PreviewRefusal, ...] = field(default=(), compare=False)

    @classmethod
    def of(cls, page: PageResult) -> "PageSaid":
        """The picture is taken whatever ``readable`` is: the Fetcher gives one only when it is known to be the
        page's."""
        return cls(
            title=kept_text(page.title, max_bytes=MAX_TITLE_BYTES),
            text=kept_text(page.text, max_bytes=MAX_TEXT_BYTES) if page.readable else UntrustedText(""),
            readable=page.readable,
            image=checked_picture(page.image),
            refuses=page.refuses,
        )


def checked_picture(declared: str | None) -> CheckedLink | None:
    """A picture's address as evidence holds it: ``check_link``'s link, ``None`` when there is none or it is refused.
    Also for one read back: a release can make the check stricter than it was when the address was stored."""
    if declared is None:
        return None
    match check_link(declared):
        case Ok(value=link):
            return link
        case Err():
            return None


NO_PAGE: Final = PageSaid(title=UntrustedText(""), text=UntrustedText(""), readable=False)
"""What an item's address says when its fetch failed."""


@final
@dataclass(frozen=True, slots=True)
class Called:
    """What one source has called an item: the first title it gave, and the last. Both are empty when it never gave one;
    a read in which it gave none says nothing about the item's name."""

    source_id: SourceId
    first: UntrustedText
    now: UntrustedText


@final
@dataclass(frozen=True, slots=True)
class Evidence:
    """What an item's address says at ``revision``. The fields are ``ItemEvidence``'s."""

    revision: int
    page: PageSaid
    title_since: int
    source_titles: tuple[SourceTitle, ...]
    """Also what the next title of each source is compared with."""


def revision_of(page: PageSaid, called: Sequence[Called], held: Evidence | None) -> Evidence | None:
    """The next revision of an address, or ``None`` when it says what it said. ``called``: each source's titles for it,
    the one sighted last first.

    The first of an address is 1, read or not. After that it notices a difference and never asks what it means.
    Different is: a page that was read, when its title or text is not the held one; and a source's title, when the same
    source gave another one before. Two sources call one thing by two names, so their titles are not compared with each
    other: what a source new to the address calls it is no difference, and travels with the next revision. The title of
    a page that could not be read is not compared either, and such a page never takes the place of what is held."""
    if held is None:
        return Evidence(
            1, page, 1, tuple(SourceTitle(source_id=each.source_id, title=each.now, since=1) for each in called)
        )
    known = {each.source_id: each for each in held.source_titles}
    renamed = any(
        each.now != (known[each.source_id].title if each.source_id in known else each.first) for each in called
    )
    if not page.readable:
        page = held.page
    if not renamed and page == held.page:
        return None
    revision = held.revision + 1
    titles = [
        kept
        if (kept := known.get(each.source_id)) is not None and kept.title == each.now
        else SourceTitle(source_id=each.source_id, title=each.now, since=revision)
        for each in called
    ]
    return Evidence(
        revision=revision,
        page=page,
        title_since=held.title_since if page.title == held.page.title else revision,
        source_titles=tuple(sorted(titles, key=lambda each: each.since, reverse=True)),
    )
