"""The story aggregate."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, final

from checked_line.line import CheckedLine
from contracts.ids import ItemId, StoryId
from contracts.internal.events import Member, StoryChanged
from contracts.published import Lead
from story_desk.domain.headline import StoryWords
from story_desk.domain.identity import story_id_of
from story_desk.domain.versions import Version


@final
@dataclass(frozen=True, slots=True)
class Story:
    """Invariants: ``members`` is non-empty and holds ``lead_item_id``; ``first_seen <= last_seen``; every change
    returns a new value with the :func:`next_version`."""

    story_id: StoryId
    version: int
    follows: StoryId | None
    headline: CheckedLine
    summary: tuple[CheckedLine, ...]
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...]
    versions: tuple[frozenset[Version], ...]
    """The versions each title in it names, its sources' and its pages': a set per title, never one set of them all.
    They belong to the story, so that two versions stay apart also while nothing is known of what it means."""
    first_seen: datetime
    last_seen: datetime


_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECOND: Final = timedelta(milliseconds=1)


def next_version(held: int | None, now: datetime) -> int:
    """One more than ``held``, or the time in milliseconds when that is more.

    A consumer keeps the highest version it has seen. Counting from 1, a story whose desk was restored to an earlier
    time (or rebuilt) would come back below what consumers hold, and they would ignore its changes until the count had
    caught up. The clock is ahead of every version given out before the loss."""
    return max((held or 0) + 1, (now - _EPOCH) // _MILLISECOND)


def found(
    item: Member,
    lead: Lead,
    headline: CheckedLine,
    summary: tuple[CheckedLine, ...],
    versions: tuple[frozenset[Version], ...],
    seen: datetime,
    follows: StoryId | None,
    *,
    held: bool,
    now: datetime,
) -> Story:
    """A new story with one member, its lead. ``held``: another story holds that item already. It decides the id
    (``identity.story_id_of``); ``follows`` does not say it, because an item's first story can follow another item's."""
    return Story(
        story_id=story_id_of(item.item_id, item.revision, held=held),
        version=next_version(None, now),
        follows=follows,
        headline=headline,
        summary=summary,
        lead=lead,
        lead_item_id=item.item_id,
        members=(item,),
        versions=_each_once(versions),
        first_seen=seen,
        last_seen=seen,
    )


def sighted(story: Story, seen: datetime, *, now: datetime) -> Story:
    """A held member seen again: ``last_seen`` moves (a new version). Sightings come in any order, so one from before
    ``first_seen`` moves that instead, and one in between changes nothing: the same story, the same version."""
    first, last = min(story.first_seen, seen), max(story.last_seen, seen)
    if (first, last) == (story.first_seen, story.last_seen):
        return story
    return replace(story, version=next_version(story.version, now), first_seen=first, last_seen=last)


def joined(
    story: Story, item: Member, versions: tuple[frozenset[Version], ...], seen: datetime, *, now: datetime
) -> Story:
    """A new member, seen at ``seen``, with the ``versions`` of its titles. Headline, summary and lead stay."""
    return replace(
        story,
        version=next_version(story.version, now),
        members=(*story.members, item),
        versions=_each_once((*story.versions, *versions)),
        first_seen=min(story.first_seen, seen),
        last_seen=max(story.last_seen, seen),
    )


def reread(
    story: Story, item: Member, versions: tuple[frozenset[Version], ...], words: StoryWords | None, *, now: datetime
) -> Story:
    """A held member's newer text, or newer titles, and their ``versions``. ``words``: what the story is told with from
    now on, when ``item`` is its lead and can be read for the first time; ``None`` leaves them as they are."""
    leads = item.item_id == story.lead_item_id
    changed = replace(
        story,
        version=next_version(story.version, now),
        members=tuple(item if each.item_id == item.item_id else each for each in story.members),
        versions=_each_once((*story.versions, *versions)),
        lead=story.lead.model_copy(update={"readable": True}) if leads and item.readable else story.lead,
    )
    return changed if words is None else replace(changed, headline=words.headline, summary=words.summary)


def _each_once(versions: tuple[frozenset[Version], ...]) -> tuple[frozenset[Version], ...]:
    return tuple(dict.fromkeys(versions))


def worth_telling(before: Story | None, after: Story) -> bool:
    """Whether a reader would see a difference: in which items a story has, its headline, its summary or its lead. Not
    in when it was seen, nor in which revision of an item it holds."""
    return before is None or _told(before) != _told(after)


def _told(story: Story) -> tuple[object, ...]:
    return {member.item_id for member in story.members}, story.headline, story.summary, story.lead


def as_event(story: Story) -> StoryChanged:
    return StoryChanged(
        story_id=story.story_id,
        version=story.version,
        follows=story.follows,
        headline=story.headline,
        summary=story.summary,
        lead=story.lead,
        lead_item_id=story.lead_item_id,
        members=story.members,
        first_seen=story.first_seen,
        last_seen=story.last_seen,
    )
