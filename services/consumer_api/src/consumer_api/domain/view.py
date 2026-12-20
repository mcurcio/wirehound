"""The view's record of one story and the feed rule."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from contracts.ids import Host, StoryId
from contracts.internal.events import StoryChanged
from contracts.published import Lead, StoryPicture, Summary

FEED_LIMIT: Final = 200
"""Entries per feed document (placeholder)."""


@final
@dataclass(frozen=True, slots=True)
class FoldedIn:
    """Another original that reports the story: its link and its publisher."""

    link: CheckedLink
    publisher: Host


@final
@dataclass(frozen=True, slots=True)
class ViewStory:
    story_id: StoryId
    revision: int
    """The story's record counter: a member that joins quietly makes a new one, with no new told version."""
    headline: CheckedLine
    lead: Lead
    first_seen: datetime
    follows: StoryId | None
    summary: Summary | None
    folded_in: tuple[FoldedIn, ...]
    """The other originals that report it, in member order, without the lead's."""
    changed_at: datetime
    """When it last changed for a reader."""
    pictures: tuple[StoryPicture, ...] = ()
    """In the story's order."""
    earlier: CheckedLine | None = None
    """The headline of the story it follows, as of now: joined in when the feed is read, never kept."""


def viewed(story: StoryChanged, changed_at: datetime) -> ViewStory:
    """What the view keeps of a story. ``changed_at``: the time of the event that brought it."""
    return ViewStory(
        story_id=story.story_id,
        revision=story.revision,
        headline=story.headline,
        lead=story.lead,
        first_seen=story.first_seen,
        follows=story.follows,
        summary=story.summary,
        folded_in=tuple(
            FoldedIn(member.link, member.publisher)
            for member in story.members
            if member.item_id != story.lead_item_id and member.link != story.lead.url
        ),
        changed_at=changed_at,
        pictures=story.pictures,
    )


def in_feed(story: ViewStory) -> bool:
    """M1: every story (before M2 rates them). M2 keeps "not for you" out unless the install turns it on."""
    return True
