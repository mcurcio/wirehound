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
from contracts.internal.events import Member, StoryChanged
from contracts.published import Lead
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

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
STORY = StoryId(UUID("01890000-0000-7000-8000-000000000001"))
ITEM = ItemId("ab" * 32)
FIRST: Final = 1_767_323_040_000
"""``NOW`` in milliseconds: the version of a story founded then."""


def _member(revision: int = 1) -> Member:
    link = check_link("https://example.com/a")
    assert isinstance(link, Ok)
    return Member(
        item_id=ITEM, revision=revision, source_id=SourceId("a-source"), publisher=Host("example.com"), link=link.value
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

    story = found(MEMBER, lead, headline, NOW, None, now=NOW)
    assert (story.story_id, story.version) == (story_id_of(ITEM, 1), FIRST)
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
    assert story_id_of(ITEM, 1) == StoryId(UUID("06cc3db3-4b99-544f-b880-f99706b8219a"))


def test_a_title_and_the_first_text_found_one_story_and_another_text_its_own() -> None:
    assert story_id_of(ITEM, 0) == story_id_of(ITEM, 1)
    assert len({story_id_of(item, revision) for item in (ITEM, ItemId("cd" * 32)) for revision in (1, 2, 3)}) == 6


@pytest.mark.parametrize(
    ("held", "arrived", "what"),
    [
        (0, 0, "held"),
        (0, 1, "first-text"),
        (0, 4, "first-text"),
        (1, 0, "held"),
        (1, 1, "held"),
        (2, 1, "held"),
        (1, 2, "another-text"),
        (2, 5, "another-text"),
    ],
)
def test_the_first_text_is_told_from_another_one(
    held: int, arrived: int, what: Literal["held", "first-text", "another-text"]
) -> None:
    assert text_arrival(held, arrived) == what


def test_a_restored_storys_version_is_above_what_consumers_hold() -> None:
    told = next_version(next_version(None, NOW), NOW)
    an_hour_on = NOW + timedelta(hours=1)
    assert next_version(None, an_hour_on) > told, "rebuilt from nothing"
    assert next_version(FIRST, an_hour_on) > told, "restored to before the last change"
    assert next_version(told, NOW - timedelta(days=1)) == told + 1, "a clock set back"
