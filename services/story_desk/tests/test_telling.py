"""What a reader is told of a story, from one reading of one item (``domain.telling``), and how a story is told anew
(``domain.story``): pure rules, no database."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Final

import pytest

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, SourceId
from contracts.internal.events import ItemEvidence, Member
from contracts.internal.fetch import PreviewRefusal
from contracts.published import CitedLine, Summary
from primitives.fingerprint import fingerprint_of
from primitives.result import Ok
from sameness.readings import ReportReading, StoryDescription
from story_desk.domain.headline import StoryWords
from story_desk.domain.pictures import offered
from story_desk.domain.story import (
    Story,
    as_event,
    found,
    gives_words,
    joined,
    reread,
    settled,
    told_by,
    worth_sending,
)
from story_desk.domain.telling import Telling

NOW: Final = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)


def _line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


def _link(text: str) -> CheckedLink:
    checked = check_link(text)
    assert isinstance(checked, Ok)
    return checked.value


def _member(name: str = "a", *, revision: int = 1, readable: bool = True) -> Member:
    link = _link(f"https://example.com/{name}")
    return Member(
        item_id=ItemId(sha256(link.encode()).hexdigest()),
        revision=revision,
        readable=readable,
        source_id=SourceId("a-source"),
        publisher=Host("example.com"),
        link=link,
    )


def _evidence(
    item: Member, *, picture: str | None = "a", refuses: tuple[PreviewRefusal, ...] = (), revision: int | None = None
) -> ItemEvidence:
    return ItemEvidence(
        item_id=item.item_id,
        revision=item.revision if revision is None else revision,
        source_titles=(),
        title=UntrustedText("A title"),
        title_since=1,
        text=UntrustedText("What it says" if item.readable else ""),
        readable=item.readable,
        image=None if picture is None else _link(f"https://example.com/pictures/{picture}.jpg"),
        refuses=refuses,
    )


READING: Final = ReportReading(titles=(UntrustedText("A title"),), text=None, readable=False, seen=NOW)
WORDS: Final = StoryWords(
    headline=_line("A headline"), summary=Summary(opening=(CitedLine(line=_line("What happened")),))
)
DESCRIPTION: Final = StoryDescription(
    subjects=(), happening=UntrustedText("Something happened"), written_under=fingerprint_of(b"a guide")
)


def test_a_telling_is_of_the_reading_its_words_are_from() -> None:
    item = _member()
    telling = Telling.of(item, _evidence(item), READING, WORDS)
    assert telling.lead_item_id == item.item_id
    assert (telling.lead.url, telling.lead.publisher, telling.lead.readable) == (item.link, item.publisher, True)
    assert (telling.words, telling.reading) == (WORDS, READING)


def test_a_page_that_refuses_a_picture_is_founded_without_one() -> None:
    lead = _member()
    evidence = _evidence(lead, refuses=("picture",))
    story = found(
        lead,
        offered(lead, evidence),
        Telling.of(lead, evidence, READING, WORDS),
        DESCRIPTION,
        (),
        NOW,
        None,
        held=False,
        now=NOW,
    )
    assert _image(story) is None
    assert story.telling.words == WORDS


def test_a_page_that_refuses_a_summary_is_told_by_its_headline_alone() -> None:
    item = _member()
    telling = Telling.of(item, _evidence(item, refuses=("summary",)), READING, WORDS)
    assert telling.words == StoryWords(headline=WORDS.headline, summary=None)


@pytest.mark.parametrize("other", ["item", "revision"])
def test_a_telling_never_mixes_two_readings(other: str) -> None:
    item = _member(revision=2)
    mixed = _evidence(_member("b", revision=2)) if other == "item" else _evidence(item, revision=1)
    with pytest.raises(ValueError, match="not of the item at its revision"):
        Telling.of(item, mixed, READING, WORDS)


@pytest.mark.parametrize("refuses", [(), ("summary", "picture")])
def test_a_stored_telling_reads_back_as_it_was_made(refuses: tuple[PreviewRefusal, ...]) -> None:
    item = _member()
    made = Telling.of(item, _evidence(item, refuses=refuses), READING, WORDS)
    restored = Telling.restored(lead_item_id=made.lead_item_id, lead=made.lead, reading=made.reading, words=made.words)
    assert restored == made


def _story(lead: Member, *, picture: str | None = "a") -> Story:
    evidence = _evidence(lead, picture=picture)
    telling = Telling.of(lead, evidence, READING, WORDS)
    return found(lead, offered(lead, evidence), telling, DESCRIPTION, (), NOW, None, held=False, now=NOW)


def test_a_story_is_founded_with_its_own_leads_telling() -> None:
    lead, other = _member(), _member("b")
    with pytest.raises(ValueError, match="its own lead"):
        found(
            lead,
            (),
            Telling.of(other, _evidence(other), READING, WORDS),
            DESCRIPTION,
            (),
            NOW,
            None,
            held=False,
            now=NOW,
        )
    event = as_event(_story(lead))
    assert (event.headline, event.summary, event.lead_item_id) == (WORDS.headline, WORDS.summary, lead.item_id)
    assert _image(event) == _link("https://example.com/pictures/a.jpg")


def test_reading_the_lead_again_changes_neither_its_words_nor_its_picture() -> None:
    lead = _member()
    story = _story(lead)
    newer = _member(revision=2)
    again = settled(story, reread(story, newer, offered(newer, _evidence(newer)), (), now=NOW), now=NOW)
    assert (again.telling, again.pictures, again.version) == (story.telling, story.pictures, story.version)
    assert [member.revision for member in again.members] == [2]
    assert again.revision > story.revision
    assert worth_sending(story, again), "the member's revision is sent, quietly"


def test_a_story_told_anew_replaces_its_telling_whole() -> None:
    lead = _member(readable=False)
    story = _story(lead, picture=None)
    readable = _member(revision=2)
    later = reread(story, readable, offered(readable, _evidence(readable, picture="b")), (), now=NOW)
    assert gives_words(later, readable)
    words = StoryWords(
        headline=_line("A new headline"), summary=Summary(opening=(CitedLine(line=_line("What the page says")),))
    )
    reading = ReportReading(titles=READING.titles, text=UntrustedText("What it says"), readable=True, seen=NOW)
    told = settled(
        story, told_by(later, Telling.of(readable, _evidence(readable, picture="b"), reading, words), now=NOW), now=NOW
    )
    assert told.version > story.version
    assert told.telling.words == words
    assert (told.telling.lead.readable, _image(told)) == (True, _link("https://example.com/pictures/b.jpg"))
    assert told.telling.reading == reading
    assert worth_sending(story, told)
    assert not gives_words(told, readable), "words are given once"


def test_a_story_is_told_by_one_of_its_own_members() -> None:
    story, stranger = _story(_member()), _member("b")
    with pytest.raises(ValueError, match="its own members"):
        told_by(story, Telling.of(stranger, _evidence(stranger), READING, WORDS), now=NOW)
    member = joined(story, stranger, (), (), NOW, now=NOW)
    assert told_by(member, Telling.of(stranger, _evidence(stranger), READING, WORDS), now=NOW).telling.lead_item_id == (
        stranger.item_id
    )


@pytest.mark.parametrize(
    ("lead_readable", "item", "gives"),
    [
        (False, _member(revision=2), True),
        (False, _member(revision=2, readable=False), False),
        (True, _member(revision=2), False),
        (False, _member("b"), True),
        (False, _member("b", readable=False), False),
        (True, _member("b"), False),
    ],
    ids=[
        "lead-read-first",
        "lead-not-readable",
        "lead-read-before",
        "another-member-while-lead-unreadable",
        "another-member-not-readable",
        "another-member-after-lead-read",
    ],
)
def test_who_gives_a_story_its_words(lead_readable: bool, item: Member, gives: bool) -> None:
    assert gives_words(_story(_member(readable=lead_readable)), item) is gives


def _image(told: Any) -> object:
    """The one picture a story told from its lead shows, or ``None``."""
    return told.pictures[0].url if told.pictures else None
