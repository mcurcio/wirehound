"""The story aggregate."""

from dataclasses import dataclass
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
    raise NotImplementedError


def sighted(story: Story, seen: datetime) -> Story:
    """A held member seen again: ``last_seen`` moves (a new version)."""
    raise NotImplementedError


def joined(story: Story, item: Member, seen: datetime) -> Story:
    """A new member (S2: a "same" verdict)."""
    raise NotImplementedError


def as_event(story: Story) -> StoryChanged:
    raise NotImplementedError
