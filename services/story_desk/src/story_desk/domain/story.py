"""The story aggregate."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import final

from checked_line.line import CheckedLine
from contracts.ids import ItemId, StoryId
from contracts.internal.events import Member, StoryChanged
from contracts.published import Lead


@final
@dataclass(frozen=True, slots=True)
class Story:
    """Invariants: ``members`` is non-empty and holds ``lead_item_id``; ``first_seen <= last_seen``; every change
    returns a new value with ``version + 1``."""

    story_id: StoryId
    version: int
    follows: StoryId | None
    headline: CheckedLine
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...]
    first_seen: datetime
    last_seen: datetime


def found(
    story_id: StoryId, item: Member, lead: Lead, headline: CheckedLine, seen: datetime, follows: StoryId | None
) -> Story:
    """A new story at version 1 with one member, its lead."""
    return Story(
        story_id=story_id,
        version=1,
        follows=follows,
        headline=headline,
        lead=lead,
        lead_item_id=item.item_id,
        members=(item,),
        first_seen=seen,
        last_seen=seen,
    )


def sighted(story: Story, seen: datetime) -> Story:
    """A held member seen again: ``last_seen`` moves (a new version). Sightings come in any order, so one from before
    ``first_seen`` moves that instead, and one in between changes nothing: the same story, the same version."""
    first, last = min(story.first_seen, seen), max(story.last_seen, seen)
    if (first, last) == (story.first_seen, story.last_seen):
        return story
    return replace(story, version=story.version + 1, first_seen=first, last_seen=last)


def joined(story: Story, item: Member, seen: datetime) -> Story:
    """A new member (S2: a "same" verdict)."""
    raise NotImplementedError


def as_event(story: Story) -> StoryChanged:
    return StoryChanged(
        story_id=story.story_id,
        version=story.version,
        follows=story.follows,
        headline=story.headline,
        lead=story.lead,
        lead_item_id=story.lead_item_id,
        members=story.members,
        first_seen=story.first_seen,
        last_seen=story.last_seen,
    )
