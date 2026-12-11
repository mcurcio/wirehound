"""The headline made from a title, the story aggregate and the link step."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from checked_line.line import MAX_WORDS, CheckedLine, check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, Member, StoryChanged
from contracts.published import Lead
from contracts.versions import versions_named
from primitives.result import Ok
from story_desk.domain.headline import cleaned_title
from story_desk.domain.identity import story_id_of, text_arrival
from story_desk.domain.placement import (
    LineRefused,
    ModelFailed,
    NewStory,
    NotOffered,
    PlacementError,
    Sighting,
    first_step,
    reason_of,
)
from story_desk.domain.story import as_event, found, next_version, sighted
from story_desk.ports import Near

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
STORY = StoryId(UUID("01890000-0000-7000-8000-000000000001"))
ITEM = ItemId("ab" * 32)
FIRST: Final = 1_767_323_040_000
"""``NOW`` in milliseconds: the version of a story founded then."""


def _member(revision: int = 1, *, readable: bool = True) -> Member:
    link = check_link("https://example.com/a")
    assert isinstance(link, Ok)
    return Member(
        item_id=ITEM,
        revision=revision,
        readable=readable,
        source_id=SourceId("a-source"),
        publisher=Host("example.com"),
        link=link.value,
    )


MEMBER = _member()


@pytest.mark.parametrize(
    ("title", "headline"),
    [
        ("  A title\n over \t two lines ", "A title over two lines"),
        ("A whole title | Site", "A whole title"),
        ("A whole title - The Site", "A whole title"),
        ("A whole title | Section | Site", "A whole title"),
        ("A whole title - Section | Site", "A whole title"),
        ("Site - a whole title", "Site - a whole title"),
        ("A tool - written in a systems language", "A tool - written in a systems language"),
        ("owner/name: a tool-kit", "owner/name: a tool-kit"),
        ("A title ends here.", "A title ends here"),
        ("A title trails off …", "A title trails off"),
        ("Does a question stay?", "Does a question stay?"),
        ("A title (2026)", "A title (2026)"),
        ("word " * 30, " ".join(["word"] * MAX_WORDS)),
        ("| - .", ""),
        ("", ""),
    ],
)
def test_a_title_is_cleaned(title: str, headline: str) -> None:
    assert cleaned_title(UntrustedText(title)).untrusted_str() == headline


@given(st.text(st.sampled_from("ab|-.,\n\t \N{LINE SEPARATOR}"), max_size=200))
def test_a_cleaned_title_is_one_short_line(title: str) -> None:
    cleaned = cleaned_title(UntrustedText(title)).untrusted_str()
    assert len(cleaned.splitlines()) <= 1
    assert cleaned == " ".join(cleaned.split())
    assert len(cleaned.split()) <= MAX_WORDS


def test_a_story_is_founded_seen_again_and_told() -> None:
    line = check_line(UntrustedText("A headline"))
    assert isinstance(line, Ok)
    headline: CheckedLine = line.value
    lead = Lead(url=MEMBER.link, publisher=MEMBER.publisher, readable=True)

    story = found(MEMBER, lead, headline, NOW, None, held=False, now=NOW)
    assert (story.story_id, story.version) == (story_id_of(ITEM, 1, held=False), FIRST)
    assert (story.members, story.lead_item_id) == ((MEMBER,), ITEM)
    assert story.first_seen == story.last_seen == NOW

    later = sighted(story, NOW + timedelta(hours=1), now=NOW)
    assert later == replace(story, version=FIRST + 1, last_seen=NOW + timedelta(hours=1))
    assert sighted(later, NOW + timedelta(minutes=1), now=NOW) == later, (
        "an older sighting arriving late changes nothing"
    )
    earlier = sighted(later, NOW - timedelta(hours=1), now=NOW + timedelta(seconds=1))
    assert earlier == replace(later, version=FIRST + 1000, first_seen=NOW - timedelta(hours=1))

    assert as_event(later) == StoryChanged(
        story_id=story.story_id,
        version=FIRST + 1,
        headline=headline,
        lead=lead,
        lead_item_id=MEMBER.item_id,
        members=(MEMBER,),
        first_seen=NOW,
        last_seen=NOW + timedelta(hours=1),
    )


def test_the_link_step() -> None:
    assert first_step(STORY, (), max_distance=0, offer=0) == Sighting(STORY)
    assert first_step(None, (), max_distance=0, offer=0) == NewStory()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ModelFailed("unavailable"), "model-unavailable"),
        (NotOffered(STORY), "not-offered"),
        (LineRefused("mention"), "line-refused-mention"),
    ],
)
def test_why_an_item_waits(error: PlacementError, reason: str) -> None:
    assert reason_of(error) == reason


def test_a_story_has_the_same_id_however_often_it_is_founded() -> None:
    """The value itself: ids are permanent, so a change of the rule must fail here."""
    assert story_id_of(ITEM, 1, held=False) == StoryId(UUID("06cc3db3-4b99-544f-b880-f99706b8219a"))


def test_an_items_first_story_has_one_id_and_each_later_one_its_own() -> None:
    items = (ITEM, ItemId("cd" * 32))
    first = {item: {story_id_of(item, revision, held=False) for revision in (1, 2, 3)} for item in items}
    assert [len(ids) for ids in first.values()] == [1, 1]
    later = {story_id_of(item, revision, held=True) for item in items for revision in (2, 3)}
    assert len(later.union(*first.values())) == 6


@pytest.mark.parametrize(
    ("held", "arrived", "what"),
    [
        ((1, "Tool 1.2.304", False), (1, "Tool 1.2.304", False), "held"),
        ((2, "Tool 1.2.304", True), (1, "Tool 1.2.304", False), "held"),
        ((1, "Tool 1.2.304", False), (2, "Tool 1.2.304", True), "first-text"),
        ((1, "A title", False), (4, "Another title", True), "first-text"),
        ((1, "Tool 1.2.304", False), (2, "Tool 1.2.305", True), "another-text"),
        ((1, "Tool 1.2.304", False), (2, "Tool 1.2.305", False), "another-text"),
        ((1, "Tool 1.2.304", True), (2, "Tool 1.2.305", True), "another-text"),
        ((1, "Tool 1.2.304", True), (2, "Tool 1.2.305", False), "another-text"),
        ((2, "A title", True), (5, "A title", True), "another-text"),
    ],
)
def test_the_first_text_is_told_from_another_one(
    held: tuple[int, str, bool], arrived: tuple[int, str, bool], what: Literal["held", "first-text", "another-text"]
) -> None:
    """Each a revision, its title, and whether the page was read."""
    revision, title, readable = arrived
    evidence = ItemEvidence(
        item_id=ITEM,
        revision=revision,
        title=UntrustedText(title),
        text=UntrustedText("a text" if readable else ""),
        readable=readable,
        fetched_at=NOW,
    )
    apart = _near(held[1]).told_apart(versions_named(evidence.title))
    assert text_arrival(_member(held[0], readable=held[2]), evidence, told_apart=apart) == what


def _near(*titles: str) -> Near:
    return Near(STORY, tuple(versions_named(UntrustedText(title)) for title in titles))


@pytest.mark.parametrize(
    ("titles", "apart"),
    [
        (("Tool 1.2.304",), True),
        (("Tool 1.2.304", "Tool 1.2 is out"), True),
        (("Tool 1.2 is out", "A new Tool", "Tool 1.2.304"), True),
        (("Tool 1.2 is out", "A new Tool"), False),
        (("Tool 1.2.305", "Tool 1.2 is out"), False),
        (("A new Tool",), False),
        ((), False),
    ],
)
def test_a_story_is_told_apart_by_any_one_of_its_titles(titles: tuple[str, ...], apart: bool) -> None:
    assert _near(*titles).told_apart(versions_named(UntrustedText("Tool 1.2.305"))) is apart


def test_a_restored_storys_version_is_above_what_consumers_hold() -> None:
    told = next_version(next_version(None, NOW), NOW)
    an_hour_on = NOW + timedelta(hours=1)
    assert next_version(None, an_hour_on) > told, "rebuilt from nothing"
    assert next_version(FIRST, an_hour_on) > told, "restored to before the last change"
    assert next_version(told, NOW - timedelta(days=1)) == told + 1, "a clock set back"
