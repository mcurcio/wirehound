"""Which sources are due, and which entries of a read become items."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256

import pytest
from pydantic import ValidationError

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import SourceId, Url
from contracts.internal.events import ArticleTarget, ReadmeTarget, SourceTitle
from contracts.internal.fetch import Entry, FeedRequest, GitHubRepo, ListingRequest, PageResult, PreviewRefusal
from primitives.result import Ok
from sourcing.domain.items import (
    MAX_ENTRIES_PER_READ,
    MAX_EXCERPT_BYTES,
    MAX_TITLE_BYTES,
    Called,
    EntryRefusal,
    Evidence,
    PageSaid,
    SightingPlan,
    evidence_target,
    item_id_of,
    kept_text,
    plan_sightings,
    publisher_of,
    revision_of,
)
from sourcing.domain.sources import LinkRule, SourceConfig, fetch_of, next_read_of, period_of, read_id_of


def source(**changes: object) -> SourceConfig:
    fields: dict[str, object] = {
        "id": "a-source",
        "url": "https://www.news.example.com/feed",
        "kind": "feed",
        "link": "entry",
        "every_minutes": 15,
    }
    return SourceConfig.model_validate(fields | changes)


NOW = datetime(2026, 1, 9, 12, tzinfo=UTC)


def entry(link: str | None, published_at: datetime | None = None, headline_link: str | None = None) -> Entry:
    return Entry(link=link, headline_link=headline_link, title=UntrustedText("t"), published_at=published_at)


def plan(of: SourceConfig, entries: Sequence[Entry], read_from: str | None = None) -> SightingPlan:
    return plan_sightings(of, entries, read_from=Url(read_from or of.url), now=NOW)


def checked(link: str) -> CheckedLink:
    result = check_link(link)
    assert isinstance(result, Ok)
    return result.value


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"id": "A source"}, "id"),
        ({"id": "a" * 64}, "id"),
        ({"url": "news.example.com/feed"}, "absolute"),
        ({"url": "file:///etc/hosts"}, "absolute"),
        ({"every_minutes": 0}, "every_minutes"),
        ({"max_age_days": 0}, "max_age_days"),
        ({"link": "linked-article"}, "link"),
        ({"kind": "listing"}, "needs an extractor"),
        ({"extractor": "github-trending"}, "takes no extractor"),
        ({"schedule": "hourly"}, "schedule"),
    ],
)
def test_a_bad_source_is_refused(changes: dict[str, object], problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        source(**changes)


def test_a_period_starts_when_the_epoch_minutes_divide() -> None:
    midnight = datetime(2026, 1, 2, tzinfo=UTC)
    periods = [period_of(source(), midnight + timedelta(minutes=minute, seconds=59)) for minute in range(60)]
    assert periods == [midnight + timedelta(minutes=minute // 15 * 15) for minute in range(60)]
    india = midnight.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert period_of(source(every_minutes=1440), india + timedelta(hours=23)) == midnight
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    assert period_of(source(every_minutes=10**12), midnight) == epoch, "a period longer than time itself"


def test_a_read_is_named_by_its_source_and_its_period_in_utc() -> None:
    period = datetime(2026, 1, 2, 5, 34, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert read_id_of(SourceId("a-source"), period) == "a-source@2026-01-02T00:04Z"
    assert next_read_of(SourceId("a-source")) != next_read_of(SourceId("b-source"))


def test_a_read_is_one_fetch_of_the_sources_page() -> None:
    assert fetch_of(source()) == FeedRequest(url=Url("https://www.news.example.com/feed"))
    listing = source(kind="listing", extractor="github-trending", url="https://github.com/trending")
    assert fetch_of(listing) == ListingRequest(url=Url("https://github.com/trending"), extractor="github-trending")


@pytest.mark.parametrize(
    ("rule", "link", "refusal"),
    [
        ("entry", None, "no-link"),
        ("entry", "http://example.com/a", "link-refused"),
        ("entry", "/relative", "link-refused"),
        ("entry", "https://news.example.com/a", None),
        ("repo", "https://github.com/owner/name.js", None),
        ("repo", "https://github.com/owner", "not-a-repo"),
        ("repo", "https://github.com/owner/name/issues", "not-a-repo"),
        ("repo", "https://github.com/owner/name?tab=readme", "not-a-repo"),
        ("repo", "https://gitlab.com/owner/name", "not-a-repo"),
    ],
)
def test_each_link_rule(rule: LinkRule, link: str | None, refusal: EntryRefusal | None) -> None:
    found = plan(source(link=rule), [entry(link, headline_link="https://example.org/b")])
    assert found.refused == ({} if refusal is None else {refusal: 1})
    assert [accepted.link for accepted in found.accepted] == ([link] if refusal is None else [])


@pytest.mark.parametrize(
    ("link", "headline_link", "refusal"),
    [
        ("https://news.example.com/item?id=1", "https://example.com/a", None),
        (None, "https://example.com/a", None),
        ("https://news.example.com/item?id=1", None, "aggregator-link"),
        ("https://news.example.com/item?id=1", "https://news.example.com/item?id=2", "aggregator-link"),
        ("https://news.example.com/item?id=1", "http://example.com/a", "link-refused"),
    ],
)
def test_a_headline_link_is_the_one_in_the_text_that_leaves_the_source(
    link: str | None, headline_link: str | None, refusal: EntryRefusal | None
) -> None:
    found = plan(source(link="headline-link"), [entry(link, headline_link=headline_link)])
    assert found.refused == ({} if refusal is None else {refusal: 1})
    assert [accepted.link for accepted in found.accepted] == ([headline_link] if refusal is None else [])


def test_an_entry_is_too_old_past_its_sources_days() -> None:
    a, b = "https://example.com/a", "https://example.com/b"
    week = NOW - timedelta(days=7)
    found = plan(
        source(),
        [
            entry(a, week - timedelta(seconds=1)),
            entry(b, week),
            entry(a),
            entry("https://example.com/c", NOW + timedelta(days=400)),
            entry(None, week - timedelta(days=1)),
        ],
    )
    assert [(accepted.link, accepted.published_at) for accepted in found.accepted] == [
        (b, week),
        (a, None),
        ("https://example.com/c", NOW + timedelta(days=400)),
    ]
    assert found.refused == {"too-old": 2}, "whatever else is wrong with one"

    lasting = source(max_age_days=10**12)
    assert len(plan(lasting, [entry(a, datetime(1, 1, 1, tzinfo=UTC))]).accepted) == 1


def test_entries_keep_the_page_order_and_the_first_of_duplicates() -> None:
    early, late = NOW - timedelta(days=2), NOW - timedelta(days=1)
    found = plan(
        source(),
        [
            entry("https://www.example.com/b?utm_source=feed", early),
            entry(None),
            entry("https://example.com/a"),
            entry("https://www.example.com/b", late),
            entry(None),
        ],
    )
    assert [(accepted.link, accepted.published_at) for accepted in found.accepted] == [
        ("https://www.example.com/b", early),
        ("https://example.com/a", None),
    ]
    assert found.accepted[0].publisher == "example.com"
    assert found.refused == {"no-link": 2, "repeated": 1}


def test_entries_past_the_limit_are_not_looked_at() -> None:
    """Whether they would be accepted or not."""
    links = [f"https://example.com/{number}" for number in range(MAX_ENTRIES_PER_READ + 3)]
    found = plan(source(), [entry(link) for link in links])
    assert [accepted.link for accepted in found.accepted] == links[:MAX_ENTRIES_PER_READ]
    assert found.refused == {"over-limit": 3}

    found = plan(source(), [entry("http://example.com/")] * (MAX_ENTRIES_PER_READ + 3))
    assert found.refused == {"link-refused": MAX_ENTRIES_PER_READ, "over-limit": 3}


def test_old_entries_take_no_place_from_the_news_behind_them() -> None:
    """An archive listed oldest first."""
    old = [entry(f"https://example.com/old/{number}", NOW - timedelta(days=900)) for number in range(600)]
    links = [f"https://example.com/{number}" for number in range(MAX_ENTRIES_PER_READ + 3)]
    found = plan(source(), [*old, *(entry(link, NOW) for link in links)])
    assert [accepted.link for accepted in found.accepted] == links[:MAX_ENTRIES_PER_READ]
    assert found.refused == {"too-old": 600, "over-limit": 3}


PRIVATE = "https://feeds.example.com/rss?token=a-token&utm_source=x"


@pytest.mark.parametrize("rule", ["entry", "headline-link"])
@pytest.mark.parametrize(
    "link",
    [
        "https://feeds.example.com/rss?token=a-token",
        "https://FEEDS.example.com/rss?token=a-token&utm_source=x#post-1",
        "https://feeds.example.com/%72ss?token=a%2Dtoken",
    ],
)
@pytest.mark.parametrize(
    ("listed", "read_from"),
    [
        (PRIVATE, "https://cdn.example.org/feed.xml"),
        ("https://www.news.example.com/feed", PRIVATE),
        ("https://www.news.example.com/feed", "https://reader:key@feeds.example.com:443/rss?token=a-token"),
        ("http://feeds.example.com/rss?token=a-token", "https://cdn.example.org/feed.xml"),
    ],
    ids=["listed", "redirected", "with-a-login", "over-http"],
)
def test_the_address_a_source_is_read_at_is_never_an_items_link(
    rule: LinkRule, link: str, listed: str, read_from: str
) -> None:
    """It can be private, and every reader of the feed would get it."""
    own, other = entry(link, headline_link=link), "https://feeds.example.org/post?id=1"
    found = plan(source(url=listed, link=rule), [own, entry(other, headline_link=other)], read_from)
    assert [accepted.link for accepted in found.accepted] == [other]
    assert sum(found.refused.values()) == 1


def test_an_item_is_its_link() -> None:
    link = checked("https://www.Example.com/a?ref=x")
    assert item_id_of(link) == sha256(b"https://www.example.com/a").hexdigest()
    assert publisher_of(link) == "example.com"


def test_what_an_items_evidence_is() -> None:
    repo, article = checked("https://github.com/owner/name"), checked("https://example.com/a")
    assert evidence_target(repo) == ReadmeTarget(repo=GitHubRepo(owner="owner", name="name"))
    assert evidence_target(article) == ArticleTarget(url=Url(article))
    inside = checked("https://github.com/owner/name/releases/tag/v1")
    assert evidence_target(inside) == ArticleTarget(url=Url(inside))


def test_kept_text_is_cut_at_a_character() -> None:
    assert kept_text(UntrustedText("aéé"), max_bytes=4) == UntrustedText("aé")
    assert kept_text(UntrustedText("a\x00\ud800\tb\r\n"), max_bytes=100) == UntrustedText("a\tb\r\n")


def test_what_a_source_says_of_an_entry_is_kept_to_a_bound() -> None:
    long = UntrustedText("é\x00" * 4000)
    entries = [
        Entry(link="https://example.com/a", title=long, excerpt=long),
        Entry(link="https://example.com/b", title=UntrustedText("")),
    ]
    first, second = plan(source(), entries).accepted
    assert first.title.untrusted_str() == "é" * (MAX_TITLE_BYTES // 2)
    assert first.excerpt is not None
    assert first.excerpt.untrusted_str() == "é" * (MAX_EXCERPT_BYTES // 2)
    assert (second.title, second.excerpt) == (UntrustedText(""), None)


def test_a_title_of_blanks_is_none() -> None:
    blank, spaced = (
        Entry(link=f"https://example.com/{n}", title=UntrustedText(title))
        for n, title in enumerate([" \n\x00", " a b "])
    )
    found = plan(source(), [blank, spaced])
    assert [accepted.title.untrusted_str() for accepted in found.accepted] == ["", "a b"]


def said(title: str, text: str | None) -> PageSaid:
    """``text`` is ``None`` for a page that could not be read."""
    return PageSaid(UntrustedText(title), UntrustedText(text or ""), readable=text is not None)


A_SOURCE, ANOTHER = SourceId("a-source"), SourceId("another")


def called(title: str, *, first: str | None = None, by: SourceId = A_SOURCE) -> Called:
    return Called(by, first=UntrustedText(title if first is None else first), now=UntrustedText(title))


def since(revision: int, title: str, by: SourceId = A_SOURCE) -> SourceTitle:
    return SourceTitle(source_id=by, title=UntrustedText(title), since=revision)


def held(page: PageSaid, revision: int = 4) -> Evidence:
    """Of a page titled so from revision 3 on, and called ``As listed`` by its source from 2 on."""
    return Evidence(revision, page, 3, (since(2, "As listed"),))


READ, UNREAD = said("A title", "a text"), said("A title", None)


@pytest.mark.parametrize(
    ("before", "now", "title_since"),
    [
        (READ, READ, None),
        (READ, said("A title", "another"), 3),
        (READ, said("Another title", "a text"), 5),
        (READ, said("Sign in", None), None),
        (UNREAD, READ, 3),
        (UNREAD, said("A title", ""), 3),
        (UNREAD, UNREAD, None),
        (UNREAD, said("Tool 1.2.305", None), None),
    ],
)
def test_a_page_that_was_read_is_compared_whole_and_another_not_at_all(
    before: PageSaid, now: PageSaid, title_since: int | None
) -> None:
    """``title_since``: the revision that brought the page's title, when there is a new revision."""
    found = revision_of(now, [called("As listed")], held(before))
    assert found == (None if title_since is None else replace(held(now), revision=5, title_since=title_since))


@pytest.mark.parametrize(
    ("titles", "told"),
    [
        ([called("As listed")], None),
        ([called("Renamed")], [since(5, "Renamed")]),
        ([called("Another's name", by=ANOTHER), called("As listed")], None),
        (
            [called("Another's name", by=ANOTHER), called("Renamed")],
            [since(5, "Another's name", ANOTHER), since(5, "Renamed")],
        ),
        (
            [called("As listed"), called("Renamed", first="Another's name", by=ANOTHER)],
            [since(5, "Renamed", ANOTHER), since(2, "As listed")],
        ),
        (
            [called("Renamed later", first="x", by=ANOTHER), called("Renamed")],
            [since(5, "Renamed later", ANOTHER), since(5, "Renamed")],
        ),
    ],
    ids=["same", "renamed", "another-source", "with-another-source", "renamed-before-any-fetch", "both"],
)
@pytest.mark.parametrize("now", [READ, said("Sign in", None)], ids=["read", "unread"])
def test_a_sources_title_is_compared_with_its_own_last_one(
    titles: list[Called], told: list[SourceTitle] | None, now: PageSaid
) -> None:
    found = revision_of(now, titles, held(READ))
    assert found == (None if told is None else Evidence(5, READ, 3, tuple(told))), (
        "a page that cannot be read any more takes nothing away"
    )
    if found is not None:
        assert revision_of(now, titles, found) is None


def test_the_first_revision_of_an_address_is_one_read_or_not() -> None:
    titles = [called("Newest", by=ANOTHER), called("As listed")]
    for page in (READ, UNREAD):
        told = (since(1, "Newest", ANOTHER), since(1, "As listed"))
        assert revision_of(page, titles, None) == Evidence(1, page, 1, told)


PICTURE, ANOTHER_PICTURE = checked("https://cdn.example.com/a.jpg"), checked("https://cdn.example.com/a-640.jpg")


def fetched(image: str | None, *, readable: bool = True, refuses: tuple[PreviewRefusal, ...] = ()) -> PageResult:
    return PageResult(
        kind="readme",
        final_url=Url("https://github.com/owner/a"),
        title=UntrustedText("owner/a: A thing"),
        text=UntrustedText("about it" if readable else ""),
        readable=readable,
        image=image,
        refuses=refuses,
    )


@pytest.mark.parametrize(
    "image", [None, "http://cdn.example.com/a.jpg", "https://10.0.0.1/a.jpg", "https://cdn.lan/a.jpg", "/a.jpg"]
)
def test_a_picture_that_is_no_checked_link_is_dropped_and_the_text_kept(image: str | None) -> None:
    said = PageSaid.of(fetched(image, refuses=("picture",)))
    assert (said.image, said.refuses) == (None, ("picture",))
    assert (said.title.untrusted_str(), said.text.untrusted_str(), said.readable) == (
        "owner/a: A thing",
        "about it",
        True,
    )


@pytest.mark.parametrize("readable", [True, False], ids=["read", "repository-without-readme"])
def test_a_picture_is_kept_as_its_checked_link(readable: bool) -> None:
    said = PageSaid.of(fetched("https://CDN.example.com/a.jpg?utm_source=x", readable=readable))
    assert (said.image, said.readable) == (PICTURE, readable)


def test_a_picture_alone_makes_no_revision() -> None:
    with_picture = replace(READ, image=PICTURE, refuses=("summary",))
    assert revision_of(replace(READ, image=ANOTHER_PICTURE), [called("As listed")], held(with_picture)) is None
    assert revision_of(READ, [called("As listed")], held(with_picture)) is None


def test_a_picture_travels_with_the_next_revision() -> None:
    now = replace(said("A title", "another"), image=ANOTHER_PICTURE, refuses=("picture",))
    found = revision_of(now, [called("As listed")], held(replace(READ, image=PICTURE)))
    assert found is not None
    assert (found.revision, found.page.image, found.page.refuses) == (5, ANOTHER_PICTURE, ("picture",))
    renamed = revision_of(replace(READ, image=ANOTHER_PICTURE), [called("Renamed")], held(replace(READ, image=PICTURE)))
    assert renamed is not None
    assert renamed.page.image == ANOTHER_PICTURE


def test_a_page_no_longer_read_keeps_its_picture() -> None:
    before = replace(READ, image=PICTURE, refuses=("summary",))
    found = revision_of(said("Sign in", None), [called("Renamed")], held(before))
    assert found is not None
    assert (found.page.image, found.page.refuses) == (PICTURE, ("summary",))
