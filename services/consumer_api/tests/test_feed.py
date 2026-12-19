"""The feed document against RFC 4287, and who may read it."""

import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import pytest
from pydantic import SecretStr

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from consumer_api.adapters.atom import FeedgenAtom
from consumer_api.adapters.consumers import (
    ConfiguredConsumers,
    ConsumerCredential,
    ConsumersFileError,
    load_consumers,
)
from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import ViewStory
from consumer_api.ports import FeedPage
from contracts.ids import ConsumerName, Host, StoryId
from contracts.published import Lead, Summary
from primitives.result import Ok

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
ATOM = "{http://www.w3.org/2005/Atom}"
SELF = "https://news.example.com/feed.atom"


def line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


def story(number: int, headline: str = "A headline", **changes: object) -> ViewStory:
    link = check_link(f"https://example.com/{number}?a=1&b=2")
    assert isinstance(link, Ok)
    made = ViewStory(
        story_id=StoryId(UUID(f"01890000-0000-7000-8000-{number:012}")),
        version=1,
        headline=line(headline),
        lead=Lead(url=link.value, publisher=Host("example.com"), readable=True),
        first_seen=NOW + timedelta(hours=number),
        follows=None,
        summary=None,
        folded_in=(),
        changed_at=NOW + timedelta(hours=number),
    )
    return replace(made, **changes)  # type: ignore[arg-type]


def render(*stories: ViewStory) -> bytes:
    renderer = FeedgenAtom(feed_id="tag:news.example.com,2026:feed", title="News & more", self_url=SELF)
    return renderer.render(stories)


def parsed(document: bytes) -> ET.Element:
    return ET.fromstring(document)  # noqa: S314 - our own document


def _one(element: ET.Element, name: str) -> str:
    """The text of a child RFC 4287 allows exactly once."""
    (child,) = element.findall(f"{ATOM}{name}")
    assert child.text
    return child.text


def test_the_document_holds_what_rfc_4287_requires() -> None:
    document = render(story(2, "Cats & dogs < birds"), story(1))
    assert document.startswith(b"<?xml")
    feed = parsed(document)
    assert feed.tag == f"{ATOM}feed"
    assert (_one(feed, "id"), _one(feed, "title")) == ("tag:news.example.com,2026:feed", "News & more")
    assert datetime.fromisoformat(_one(feed, "updated")) == NOW + timedelta(hours=2), "the newest entry's"
    (self_link,) = feed.findall(f"{ATOM}link")
    assert self_link.attrib == {"href": SELF, "rel": "self", "type": "application/atom+xml"}

    first, second = feed.findall(f"{ATOM}entry")
    assert _one(first, "id") == "urn:uuid:01890000-0000-7000-8000-000000000002"
    assert (_one(first, "title"), _one(second, "title")) == ("Cats & dogs < birds", "A headline")
    for hours, entry in ((2, first), (1, second)):
        updated = _one(entry, "updated")
        assert updated.endswith("+00:00")
        assert datetime.fromisoformat(updated) == NOW + timedelta(hours=hours)
        assert _one(entry, "published") == updated, "it has not changed since it was first seen"
        assert entry.findall(f"{ATOM}summary") == []
        (link,) = entry.findall(f"{ATOM}link")
        assert link.attrib["href"] == f"https://example.com/{hours}?a=1&b=2"
        assert link.get("rel", "alternate") == "alternate", "RFC 4287 §4.2.7.2: no rel means alternate"
        (author,) = entry.findall(f"{ATOM}author")
        assert _one(author, "name") == "example.com"


def links(*urls: str) -> tuple[CheckedLink, ...]:
    return tuple(checked.value for checked in map(check_link, urls) if isinstance(checked, Ok))


def test_an_entry_says_what_changed_and_who_else_reports_it() -> None:
    changed = story(
        1,
        summary=Summary(opening=(line("It is < 5 & free"), line("From May")), key_points=(line("Free for all"),)),
        earlier=line("A plan & a date"),
        folded_in=links("https://example.org/b?x=1&y='2'", "https://example.net/c"),
        changed_at=NOW + timedelta(days=3),
    )
    feed = parsed(render(story(2), changed))
    assert datetime.fromisoformat(_one(feed, "updated")) == NOW + timedelta(days=3), (
        "the one changed last, not the first"
    )
    entry = feed.findall(f"{ATOM}entry")[1]
    assert datetime.fromisoformat(_one(entry, "updated")) == NOW + timedelta(days=3)
    assert datetime.fromisoformat(_one(entry, "published")) == NOW + timedelta(hours=1)
    (summary,) = entry.findall(f"{ATOM}summary")
    assert summary.attrib == {"type": "html"}
    (second,) = links("https://example.org/b?x=1&y='2'")
    assert summary.text == (
        "<p>It is &lt; 5 &amp; free</p><p>From May</p><p>Free for all</p><p>Update to: A plan &amp; a date</p>"
        f'<p>Also reported here:</p><ul><li><a href="{escape(second)}">{escape(second)}</a></li>'
        '<li><a href="https://example.net/c">https://example.net/c</a></li></ul>'
    )


@pytest.mark.parametrize(
    ("shown", "html"),
    [
        ({"summary": Summary(opening=(line("Only this"),))}, "<p>Only this</p>"),
        ({"earlier": line("Before")}, "<p>Update to: Before</p>"),
        (
            {"folded_in": links("https://example.org/b")},
            '<p>Also reported here:</p><ul><li><a href="https://example.org/b">https://example.org/b</a></li></ul>',
        ),
    ],
)
def test_each_part_of_a_summary_comes_alone_too(shown: dict[str, object], html: str) -> None:
    (entry,) = parsed(render(story(1, **shown))).findall(f"{ATOM}entry")  # type: ignore[arg-type]
    assert _one(entry, "summary") == html


def test_entry_ids_are_unique_and_stay_with_their_story() -> None:
    stories = [story(number) for number in range(1, 51)]
    ids = [_one(entry, "id") for entry in parsed(render(*stories)).findall(f"{ATOM}entry")]
    assert len(set(ids)) == len(stories)
    changed = [replace(each, version=2, headline=line("Another")) for each in stories]
    assert [_one(entry, "id") for entry in parsed(render(*changed)).findall(f"{ATOM}entry")] == ids


def test_the_same_page_is_the_same_bytes() -> None:
    assert render(story(1), story(2)) == render(story(1), story(2))
    elsewhere = timezone(timedelta(hours=5))
    assert render(story(1, first_seen=NOW.astimezone(elsewhere))) == render(story(1, first_seen=NOW))


def test_an_empty_feed_is_whole_and_repeatable() -> None:
    feed = parsed(render())
    assert _one(feed, "updated") == "1970-01-01T00:00:00+00:00"
    assert feed.findall(f"{ATOM}entry") == []
    assert render() == render()


def test_a_character_xml_cannot_hold_does_not_break_the_feed() -> None:
    (entry,) = parsed(render(story(1, "A ￿ headline￾"))).findall(f"{ATOM}entry")
    assert _one(entry, "title") == "A  headline"


def test_the_etag_changes_exactly_when_an_entry_does() -> None:
    one, two = story(1), story(2)
    etag = FeedPage.of([one, two]).etag
    assert etag.startswith('"')
    assert etag.endswith('"')
    assert FeedPage.of([one, two]).etag == etag
    others = [[one], [two, one], [one, replace(two, version=2)], [one, two, story(3)], []]
    others += [[one, replace(two, earlier=line(earlier))] for earlier in ("What was told", "What was retold")]
    assert len({etag, *(FeedPage.of(each).etag for each in others)}) == len(others) + 1


def test_the_fingerprint_changes_with_every_setting() -> None:
    settings = {"feed_id": "urn:example:feed", "title": "News", "self_url": SELF}
    same, again = (FeedgenAtom(**settings).fingerprint for _ in range(2))
    assert same == again
    others = {FeedgenAtom(**settings | {name: "other"}).fingerprint for name in settings}
    assert len(others | {same}) == len(settings) + 1


# --- Consumers


def _hash(password: str) -> str:
    return sha256(password.encode()).hexdigest()


PASSWORD, OTHER = token_urlsafe(24), token_urlsafe(24)
READER = ConsumerCredential(ConsumerName("a-reader"), "feed", _hash(PASSWORD))
AGENT = ConsumerCredential(ConsumerName("an-agent"), "deliver", _hash(OTHER))


@pytest.mark.parametrize(
    ("name", "password", "consumer"),
    [
        ("a-reader", PASSWORD, Consumer(ConsumerName("a-reader"), "feed")),
        ("an-agent", OTHER, Consumer(ConsumerName("an-agent"), "deliver")),
        ("a-reader", OTHER, None),
        ("a-reader", "", None),
        ("a-reader", _hash(PASSWORD), None),
        ("nobody", PASSWORD, None),
        ("", "", None),
        ("a-réader", "é", None),
    ],
    ids=["reader", "agent", "anothers-password", "no-password", "the-hash", "no-such-name", "empty", "not-ascii"],
)
def test_a_consumer_is_found_by_name_and_password(name: str, password: str, consumer: Consumer | None) -> None:
    assert ConfiguredConsumers([READER, AGENT]).by_basic(name, SecretStr(password)) == consumer


@pytest.mark.parametrize("name", ["a-reader", "an-agent", "nobody"])
def test_credentials_are_compared_in_constant_time(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every credential, name and password, whatever matched; and nothing else decides."""
    compared: list[tuple[str, str]] = []

    def compare(given: str, expected: str) -> bool:
        compared.append((given, expected))
        return False

    monkeypatch.setattr("hmac.compare_digest", compare)
    assert ConfiguredConsumers([READER, AGENT]).by_basic(name, SecretStr(PASSWORD)) is None
    assert compared == [
        (_hash(name), _hash("a-reader")),
        (_hash(PASSWORD), READER.password_sha256),
        (_hash(name), _hash("an-agent")),
        (_hash(PASSWORD), AGENT.password_sha256),
    ]


def test_two_consumers_with_one_name_are_refused() -> None:
    with pytest.raises(ConsumersFileError, match="one name"):
        ConfiguredConsumers([READER, replace(AGENT, name=READER.name)])


def test_a_consumers_file_that_is_not_text_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "consumers.yaml"
    path.write_bytes(b"\xff")
    with pytest.raises(ConsumersFileError, match="not UTF-8"):
        load_consumers(path)


def test_consumers_are_read_from_yaml(tmp_path: Path) -> None:
    path = tmp_path / "consumers.yaml"
    path.write_text(f"- name: a-reader\n  scope: feed\n  password_sha256: {READER.password_sha256}\n")
    assert load_consumers(path) == (READER,)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("- name: a-reader\n  scope: feed\n  password_sha256: SECRET\n", "0.password_sha256|not 64 lower-case"),
        ("- name: a-reader\n  scope: SECRET\n  password_sha256: x\n", "0.scope"),
        ("- name: a-reader\n  scope: feed\n  password: SECRET\n", "0.password"),
        ("- {name: '', scope: feed, password_sha256: " + "a" * 64 + "}", "needs a name"),
        ("- name: SECRET: x\n", "not YAML, line 1"),
        (r'- name: "\UFFFFFFFF SECRET"', "not YAML"),
        ("- name: !!bool SECRET", "not YAML"),
        ("- name: !!timestamp SECRET", "not YAML"),
        ("- name: !SECRET x", "not YAML, line 1"),
        ("- name: " + "[" * 5000, "not YAML"),
        ("", "file: Input should be a valid list"),
    ],
    ids=[
        "not-a-hash",
        "scope",
        "field",
        "no-name",
        "not-yaml",
        "no-character",
        "no-bool",
        "no-date",
        "unknown-tag",
        "too-deep",
        "empty",
    ],
)
def test_a_bad_consumers_file_is_refused_without_showing_it(tmp_path: Path, text: str, problem: str) -> None:
    path = tmp_path / "consumers.yaml"
    secret = token_urlsafe(24)
    path.write_text(text.replace("SECRET", secret))
    with pytest.raises(ConsumersFileError, match=problem) as raised:
        load_consumers(path)
    assert secret not in str(raised.value)
    assert raised.value.__cause__ is None
