"""The headline made from a title, the story aggregate and the link step."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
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
from story_desk.domain.placement import (
    IndexKeptMoving,
    LineRefused,
    ModelFailed,
    NewStory,
    NotOffered,
    PlacementError,
    Sighting,
    first_step,
    reason_of,
)
from story_desk.domain.story import as_event, found, sighted

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
STORY = StoryId(UUID("01890000-0000-7000-8000-000000000001"))
MEMBER = Member(item_id=ItemId("ab" * 32), source_id=SourceId("a-source"), publisher=Host("example.com"))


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
    link, line = check_link("https://example.com/a"), check_line(UntrustedText("A headline"))
    assert isinstance(link, Ok)
    assert isinstance(line, Ok)
    headline: CheckedLine = line.value
    lead = Lead(url=link.value, publisher=MEMBER.publisher, readable=True)

    story = found(STORY, MEMBER, lead, headline, NOW, None)
    assert (story.version, story.members, story.lead_item_id) == (1, (MEMBER,), MEMBER.item_id)
    assert story.first_seen == story.last_seen == NOW

    later = sighted(story, NOW + timedelta(hours=1))
    assert later == replace(story, version=2, last_seen=NOW + timedelta(hours=1))
    assert sighted(later, NOW + timedelta(minutes=1)) == later, "an older sighting arriving late changes nothing"
    earlier = sighted(later, NOW - timedelta(hours=1))
    assert earlier == replace(later, version=3, first_seen=NOW - timedelta(hours=1))

    assert as_event(later) == StoryChanged(
        story_id=STORY,
        version=2,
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
        (IndexKeptMoving(), "index-kept-moving"),
    ],
)
def test_why_an_item_waits(error: PlacementError, reason: str) -> None:
    assert reason_of(error) == reason
