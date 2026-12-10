"""The view's record of one story and the feed rule."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from checked_line.line import CheckedLine
from contracts.ids import StoryId
from contracts.internal.events import StoryChanged
from contracts.published import Lead

FEED_LIMIT: Final = 200
"""Entries per feed document (placeholder)."""


@final
@dataclass(frozen=True, slots=True)
class ViewStory:
    story_id: StoryId
    version: int
    headline: CheckedLine
    lead: Lead
    first_seen: datetime
    last_seen: datetime


def viewed(story: StoryChanged) -> ViewStory:
    """What the view keeps of a story."""
    return ViewStory(
        story_id=story.story_id,
        version=story.version,
        headline=story.headline,
        lead=story.lead,
        first_seen=story.first_seen,
        last_seen=story.last_seen,
    )


def in_feed(story: ViewStory) -> bool:
    """M1: every story (before M2 rates them). M2 keeps "not for you" out unless the install turns it on."""
    return True
