"""The story aggregate: one event, its description as the judge wrote it, its subjects, the item revisions placed in
it, what a reader is told of it (its :class:`~story_desk.domain.telling.Telling`) and every member's pictures.

**Two counters** (``StoryChanged``): ``revision`` counts records, one more on every change; ``version`` counts what is
told, and moves (to the ``revision`` of that change) only when the words, the lead or the pictures' set and order do.
A member that repeats what is known joins quietly: a new ``revision``, the same ``version`` and ``told_at``."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, final

from contracts.ids import StoryId
from contracts.internal.events import Member, StoryChanged
from contracts.published import MAX_MEMBERS, StoryPicture
from sameness.readings import StoryDescription, StoryReading, SubjectId, SubjectName
from story_desk.domain.identity import story_id_of
from story_desk.domain.pictures import Offer, folded, ordered, told_set
from story_desk.domain.telling import Telling


@final
@dataclass(frozen=True, slots=True)
class Story:
    """Invariants: ``description`` was written by the judge (no story is founded without it); ``members`` is non-empty
    and holds ``telling.lead_item_id``, one member per item at the newest revision placed in this story; ``subjects``
    holds every subject the judge named for it, each once; ``first_seen <= last_seen``; every change returns a new
    value with the :func:`next_version` as its ``revision``; ``version <= revision``, and ``version`` moves only by
    :func:`settled`; ``telling`` changes only whole (:func:`told_by`); every carrier of ``pictures`` is a member."""

    story_id: StoryId
    version: int
    """What is told: the ``revision`` of the change that last told something new."""
    revision: int
    """Every record: the version a save is made over."""
    told_at: datetime
    """When ``version`` was told."""
    follows: StoryId | None
    description: StoryDescription
    subjects: tuple[SubjectId, ...]
    telling: Telling
    """The headline, summary, lead with its picture, and the lead's reading: the reading it was founded with, or its
    lead's first readable one."""
    members: tuple[Member, ...]
    first_seen: datetime
    last_seen: datetime
    pictures: tuple[StoryPicture, ...] = ()
    """Every member's, folded by address (``story_desk.domain.pictures``), in the order its ``version`` fixed."""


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
    offers: tuple[Offer, ...],
    telling: Telling,
    description: StoryDescription,
    subjects: tuple[SubjectId, ...],
    seen: datetime,
    follows: StoryId | None,
    *,
    held: bool,
    now: datetime,
) -> Story:
    """A new story with one member, its lead, told by ``telling``, showing ``offers`` (``pictures.offered``).
    ``held``: another story holds that item already, which decides the id (``identity.story_id_of``). ``follows`` is
    the judge's only: no address or title makes one. ``ValueError`` when ``telling`` is not of ``item``."""
    if telling.lead_item_id != item.item_id:
        raise ValueError("a story is founded with the telling of its own lead")
    told = next_version(None, now)
    return Story(
        story_id=story_id_of(item.item_id, item.revision, held=held),
        version=told,
        revision=told,
        told_at=now,
        follows=follows,
        description=description,
        subjects=_each_once(subjects),
        telling=telling,
        members=(item,),
        first_seen=seen,
        last_seen=seen,
        pictures=ordered(folded((), item.item_id, offers), (item,)),
    )


def _each_once(subjects: tuple[SubjectId, ...]) -> tuple[SubjectId, ...]:
    return tuple(dict.fromkeys(subjects))


def joined(
    story: Story,
    item: Member,
    offers: tuple[Offer, ...],
    subjects: tuple[SubjectId, ...],
    seen: datetime,
    *,
    now: datetime,
) -> Story:
    """A new member, seen at ``seen``, showing ``offers``; ``subjects`` the judge named for it are added. Description
    and telling stay; whether anything new is told is :func:`settled`'s to say."""
    return replace(
        story,
        revision=next_version(story.revision, now),
        members=(*story.members, item),
        pictures=folded(story.pictures, item.item_id, offers),
        subjects=_each_once((*story.subjects, *subjects)),
        first_seen=min(story.first_seen, seen),
        last_seen=max(story.last_seen, seen),
    )


def reread(
    story: Story, item: Member, offers: tuple[Offer, ...], subjects: tuple[SubjectId, ...], *, now: datetime
) -> Story:
    """A held member's newer revision, judged the same news. Its member moves to that revision and its pictures to
    ``offers``; ``subjects`` are added. The telling stays: it changes only by :func:`told_by`."""
    return replace(
        story,
        revision=next_version(story.revision, now),
        members=tuple(item if each.item_id == item.item_id else each for each in story.members),
        pictures=folded(story.pictures, item.item_id, offers),
        subjects=_each_once((*story.subjects, *subjects)),
    )


def told_by(story: Story, telling: Telling, *, now: datetime) -> Story:
    """The story told anew: its telling replaced whole, a new version. ``ValueError`` when ``telling`` is not of one of
    its members."""
    if not any(member.item_id == telling.lead_item_id for member in story.members):
        raise ValueError("a story is told by one of its own members")
    return replace(story, revision=next_version(story.revision, now), telling=telling)


def gives_words(story: Story, item: Member) -> bool:
    """Whether ``item``, placed in ``story`` as its newest revision, gives the story its words: it can be read and the
    story's lead could not. The first article in a story that can be read becomes its lead, whether it joins, is a
    member read again, or is the lead itself; once a lead can be read, it stays."""
    return item.readable and not story.telling.lead.readable


def sighted(story: Story, seen: datetime, *, now: datetime) -> Story:
    """A held member seen again: ``last_seen`` moves (a new revision, nothing told). Sightings come in any order, so
    one from before ``first_seen`` moves that instead, and one in between changes nothing: the same story, the same
    revision."""
    first, last = min(story.first_seen, seen), max(story.last_seen, seen)
    if (first, last) == (story.first_seen, story.last_seen):
        return story
    return replace(story, revision=next_version(story.revision, now), first_seen=first, last_seen=last)


def settled(before: Story, after: Story, *, now: datetime) -> Story:
    """``after``, a change of ``before``, with what it tells: when its words, its lead or its pictures' set and order
    differ, a new ``version`` (its ``revision``) told ``now``, its pictures put in the order that version fixes
    (``pictures.ordered``); else ``after`` as it is, a quiet record of the same version."""
    if _told(before) == _told(after):
        return after
    return replace(after, version=after.revision, told_at=now, pictures=ordered(after.pictures, after.members))


def worth_sending(before: Story | None, after: Story) -> bool:
    """Whether a receiver's record would differ: in what is told, in its members (which items, at which revisions) or
    in who carries its pictures. Not in when it was seen, nor in its description, subjects or the lead's reading, which
    no reader is shown."""
    return before is None or _sent(before) != _sent(after)


def _told(story: Story) -> tuple[object, ...]:
    told = story.telling
    return told.words, told.lead, told_set(story.pictures)


def _sent(story: Story) -> tuple[object, ...]:
    return _told(story), tuple((each.item_id, each.revision) for each in story.members), story.pictures


def as_event(story: Story) -> StoryChanged:
    """The published ``StoryChanged``, unchanged: description and subjects stay inside Story desk."""
    told = story.telling
    return StoryChanged(
        story_id=story.story_id,
        version=story.version,
        revision=story.revision,
        telling="lead",
        told_at=story.told_at,
        follows=story.follows,
        headline=told.words.headline,
        summary=told.words.summary,
        lead=told.lead,
        lead_item_id=told.lead_item_id,
        members=story.members[:MAX_MEMBERS],
        member_count=len(story.members),
        pictures=story.pictures,
        first_seen=story.first_seen,
        last_seen=story.last_seen,
    )


def reading_of(story: Story, names: Mapping[SubjectId, SubjectName]) -> StoryReading:
    """The story as the judge reads it: its description's happening, occurrence and date, its subjects by the names
    in ``names`` (each subject's own name; a subject missing from ``names`` is left out), and its lead's reading."""
    return StoryReading(
        story_id=story.story_id,
        subjects=tuple(names[subject] for subject in story.subjects if subject in names),
        happening=story.description.happening,
        occurrence=story.description.occurrence,
        happened_at=story.description.happened_at,
        lead=story.telling.reading,
    )
