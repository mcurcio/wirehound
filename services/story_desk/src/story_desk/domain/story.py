"""The story aggregate: one event, its description as the judge wrote it, its subjects, and the item revisions placed
in it (sameness domain page, "Story, as one event")."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, final

from checked_line.line import CheckedLine
from contracts.ids import ItemId, StoryId
from contracts.internal.events import Member, StoryChanged
from contracts.published import Lead
from sameness.readings import ReportReading, StoryDescription, StoryReading, SubjectId, SubjectName
from story_desk.domain.headline import StoryWords
from story_desk.domain.identity import story_id_of


@final
@dataclass(frozen=True, slots=True)
class Story:
    """Invariants: ``description`` was written by the judge (no story is founded without it); ``members`` is non-empty
    and holds ``lead_item_id``, one member per item at the newest revision placed in this story; ``subjects`` holds
    every subject the judge named for it, each once; ``first_seen <= last_seen``; every change returns a new value
    with the :func:`next_version`."""

    story_id: StoryId
    version: int
    follows: StoryId | None
    description: StoryDescription
    subjects: tuple[SubjectId, ...]
    lead_reading: ReportReading
    """What the judge reads of its lead: the reading it was founded with, or the lead's first readable one."""
    headline: CheckedLine
    summary: tuple[CheckedLine, ...]
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...]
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
    reading: ReportReading,
    description: StoryDescription,
    subjects: tuple[SubjectId, ...],
    words: StoryWords,
    seen: datetime,
    follows: StoryId | None,
    *,
    held: bool,
    now: datetime,
) -> Story:
    """A new story with one member, its lead. ``held``: another story holds that item already, which decides the id
    (``identity.story_id_of``). ``follows`` is the judge's only: no address or title makes one."""
    return Story(
        story_id=story_id_of(item.item_id, item.revision, held=held),
        version=next_version(None, now),
        follows=follows,
        description=description,
        subjects=_each_once(subjects),
        lead_reading=reading,
        headline=words.headline,
        summary=words.summary,
        lead=lead,
        lead_item_id=item.item_id,
        members=(item,),
        first_seen=seen,
        last_seen=seen,
    )


def _each_once(subjects: tuple[SubjectId, ...]) -> tuple[SubjectId, ...]:
    return tuple(dict.fromkeys(subjects))


def joined(story: Story, item: Member, subjects: tuple[SubjectId, ...], seen: datetime, *, now: datetime) -> Story:
    """A new member, seen at ``seen``; ``subjects`` the judge named for it are added. Description, words and lead
    stay."""
    return replace(
        story,
        version=next_version(story.version, now),
        members=(*story.members, item),
        subjects=_each_once((*story.subjects, *subjects)),
        first_seen=min(story.first_seen, seen),
        last_seen=max(story.last_seen, seen),
    )


def reread(
    story: Story,
    item: Member,
    subjects: tuple[SubjectId, ...],
    reading: ReportReading,
    words: StoryWords | None,
    *,
    now: datetime,
) -> Story:
    """A held member's newer revision, judged the same news. Its member moves to that revision; ``subjects`` are
    added. ``words`` (and ``reading`` as the lead's reading) when ``item`` is the lead and can be read for the first
    time; ``None`` leaves words and lead reading as they are."""
    leads = item.item_id == story.lead_item_id
    changed = replace(
        story,
        version=next_version(story.version, now),
        members=tuple(item if each.item_id == item.item_id else each for each in story.members),
        subjects=_each_once((*story.subjects, *subjects)),
        lead=story.lead.model_copy(update={"readable": True}) if leads and item.readable else story.lead,
    )
    if words is None:
        return changed
    return replace(changed, headline=words.headline, summary=words.summary, lead_reading=reading)


def sighted(story: Story, seen: datetime, *, now: datetime) -> Story:
    """A held member seen again: ``last_seen`` moves (a new version). Sightings come in any order, so one from before
    ``first_seen`` moves that instead, and one in between changes nothing: the same story, the same version."""
    first, last = min(story.first_seen, seen), max(story.last_seen, seen)
    if (first, last) == (story.first_seen, story.last_seen):
        return story
    return replace(story, version=next_version(story.version, now), first_seen=first, last_seen=last)


def worth_telling(before: Story | None, after: Story) -> bool:
    """Whether a reader would see a difference: in which items a story has, its headline, its summary or its lead. Not
    in when it was seen, nor in which revision of an item it holds, nor in its description or subjects, which no reader
    is shown."""
    return before is None or _told(before) != _told(after)


def _told(story: Story) -> tuple[object, ...]:
    return {member.item_id for member in story.members}, story.headline, story.summary, story.lead


def as_event(story: Story) -> StoryChanged:
    """The published ``StoryChanged``, unchanged: description and subjects stay inside Story desk."""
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


def reading_of(story: Story, names: Mapping[SubjectId, SubjectName]) -> StoryReading:
    """The story as the judge reads it: its description's happening, occurrence and date, its subjects by the names
    in ``names`` (each subject's own name; a subject missing from ``names`` is left out), and its lead reading."""
    return StoryReading(
        story_id=story.story_id,
        subjects=tuple(names[subject] for subject in story.subjects if subject in names),
        happening=story.description.happening,
        occurrence=story.description.occurrence,
        happened_at=story.description.happened_at,
        lead=story.lead_reading,
    )
