"""The view's record of one story and the feed rule."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from checked_line.line import CheckedLine
from contracts.ids import StoryId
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


def in_feed(story: ViewStory) -> bool:
    """M1: every story (before M2 rates them). M2 keeps "not for you" out unless the install turns it on."""
    raise NotImplementedError
