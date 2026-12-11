"""Story desk's ports (interfaces §8), and ``HeldItemRepository``: an item's sighting and its evidence are two events,
so the first to come has to be kept until the other does."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol, final

from checked_line.untrusted import UntrustedText, storable
from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle
from models.port import Vector
from persistence.ports import TransactionScope, WaitingWork
from story_desk.domain.headline import StoryWords
from story_desk.domain.placement import Development, Near, New, PlacementError, Same
from story_desk.domain.story import Story
from story_desk.domain.titles import newest_title


@final
@dataclass(frozen=True, slots=True)
class ReadyItem:
    """An item whose first sighting and evidence are both held, and whose newest evidence is in no story."""

    sighting: ItemSeen
    """The first one, by the time of the sighting."""
    evidence: ItemEvidence
    """The newest."""
    last_sighted_at: datetime
    """An item can be seen again before its evidence comes (a fetch that failed first)."""
    excerpts: tuple[UntrustedText | None, ...]
    """The sources' own words, one for each of ``evidence.source_titles``: those that came with that title."""
    told_by: UntrustedText | None = None
    """The title that tells it apart from the story it moves on from, once that is known."""

    @property
    def item_id(self) -> ItemId:
        return self.evidence.item_id

    @property
    def title(self) -> UntrustedText:
        """The one its news goes by, which a headline is made from: the newest, unless it is an older one that tells it
        apart. A title that still names the last version can have been edited since."""
        return newest_title(self.evidence) if self.told_by is None else self.told_by

    @property
    def excerpt(self) -> UntrustedText | None:
        """The one that came with :attr:`title`, or else with the newest source title: one from before a renaming tells
        of the last release."""
        titles = [each.title for each in self.evidence.source_titles]
        place = titles.index(self.told_by) if self.told_by in titles else 0
        return self.excerpts[place] if self.excerpts else None

    def apart_from(self, near: Near) -> "ReadyItem":
        """As news that moves on from ``near``: it goes by the newest title that tells it apart, if one does."""
        telling = near.titles_telling(self.evidence)
        return replace(self, told_by=telling[0]) if telling and self.told_by is None else self

    @classmethod
    def of(cls, sightings: Sequence[ItemSeen], evidence: Sequence[ItemEvidence]) -> "ReadyItem | None":
        """One item's sightings and evidence, in any order; ``None`` while either is missing."""
        if not sightings or not evidence:
            return None
        newest = max(evidence, key=lambda each: each.revision)
        return cls(
            sighting=min(sightings, key=lambda seen: (seen.sighted_at, seen.read_id)),
            evidence=newest,
            last_sighted_at=max(seen.sighted_at for seen in sightings),
            excerpts=tuple(_excerpt(sightings, named) for named in newest.source_titles),
        )


def _excerpt(sightings: Sequence[ItemSeen], named: SourceTitle) -> UntrustedText | None:
    """Of the sightings by the source of that title that show it, the latest read's."""
    title = storable(named.title.untrusted_str())
    showing = [
        seen
        for seen in sightings
        if seen.source_id == named.source_id and storable(seen.title.untrusted_str()) == title
    ]
    return max(showing, key=lambda seen: seen.read_id).excerpt if showing else None


class HeldItemRepository(Protocol):
    """Story desk's copy of ``items``: sightings and evidence held until an item can be placed."""

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["new", "held"]:
        """``held``: the ``(itemId, readId)`` natural key is already stored (rule 6)."""
        ...

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]: ...

    async def ready(self, item_id: ItemId, *, arriving: ItemSeen | ItemEvidence | None = None) -> ReadyItem | None:
        """``None`` while a half is missing, or once a story holds the item at the newest evidence's revision or a later
        one: another text of a placed item is ready like a new item's. ``arriving`` is the event in hand, counted
        as if held: ``prepare`` never writes, so it could not find the half it was just given. A held sighting whose
        link no longer passes its check does not count (logged, counted)."""
        ...


class StoryRepository(Protocol):
    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        """The story holding this item's newest text: a held link (item ids are hashes of links). An address whose text
        changed for good has an earlier story too."""
        ...

    async def get(self, story_id: StoryId) -> Story | None:
        """``None`` for a story not held, or held with a headline or link that no longer passes its check (logged,
        counted)."""
        ...

    async def save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]:
        """Write ``story`` over the version it was read at, ``None`` for one that is not held yet. ``moved``: another
        transaction has written it since, and nothing is changed."""
        ...


class MeaningIndex(Protocol):
    """What an item is compared with: one vector per story. Its only owner."""

    async def nearest(self, vector: Vector, *, k: int, max_distance: float) -> tuple[StoryId, ...]:
        """The ``k`` stories nearest to ``vector``, the nearest first, none farther than ``max_distance``. A vector of
        another length is from another model, whatever its name, and is not compared (logged)."""
        ...

    async def get(self, story_id: StoryId) -> Vector | None:
        """``None`` for a story with no vector: one placed before there was an index, or without a model."""
        ...

    async def put(self, story_id: StoryId, vector: Vector) -> None:
        """Insert or replace."""
        ...

    async def one_at_a_time(self) -> None:
        """Wait until no other transaction is placing an item, and keep others waiting until this one ends: what
        :meth:`nearest` answers afterwards holds until the commit. Taken before any story is written."""
        ...

    async def embedding_models(self) -> frozenset[str]:
        """The models the held vectors are from, for the check at start: vectors of two models cannot be compared."""
        ...


class ModelAnswers(Protocol):
    """When the models last answered: what tells an endpoint that is down from an item it gives no answer for. Kept with
    the records, because several pods place items. Asked and noted under :meth:`MeaningIndex.one_at_a_time`."""

    async def note(self) -> None:
        """They have placed an item."""
        ...

    async def since_tried(self, item_id: ItemId) -> bool:
        """Whether they have placed one since the waiting ``item_id`` was last tried; ``False`` for an item that does
        not wait yet."""
        ...


@final
@dataclass(frozen=True, slots=True)
class Offered:
    """A story the same-story judge may name, with what it is told of it."""

    near: Near
    story: Story


class StoryDeskScope(TransactionScope, Protocol):
    @property
    def held(self) -> HeldItemRepository: ...

    @property
    def stories(self) -> StoryRepository: ...

    @property
    def index(self) -> MeaningIndex: ...

    @property
    def waiting(self) -> WaitingWork: ...

    @property
    def answers(self) -> ModelAnswers: ...


@final
@dataclass(frozen=True, slots=True)
class Placement:
    """What ``prepare`` decided for a ready item, and what it rests on."""

    item_id: ItemId
    title: UntrustedText
    """The one its news goes by (``ReadyItem.title``)."""
    outcome: Same | Development | New | PlacementError
    vector: Vector | None
    """The item's meaning; ``None`` when it says nothing, or was not asked for."""
    offered: tuple[StoryId, ...]
    """The stories the outcome was chosen among."""
    words: StoryWords | None
    """Of the story it founds, or of the one whose lead can be read now. ``None``: none were asked for."""


class Placer(Protocol):
    """Decides where a ready item goes. One decision point for which stories are near enough."""

    async def place(self, item: ReadyItem, held_story: StoryId | None) -> Placement:
        """Ask the models. Called with no transaction open."""
        ...

    async def offered(
        self, scope: StoryDeskScope, item: ReadyItem, vector: Vector | None, held_story: StoryId | None
    ) -> tuple[Offered, ...]:
        """The stories the item may belong to, as ``scope`` sees them now; asks no model. The one that holds the item's
        last text (``held_story``) is always among them, but when the item is merely being read for the first time there
        is nothing to choose: none."""
        ...
