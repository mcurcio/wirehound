"""Story desk's ports (interfaces §8), and ``HeldItemRepository``: an item's sighting and its evidence are two events,
so the first to come has to be kept until the other does."""

from collections.abc import Sequence, Set
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, final

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen
from contracts.versions import Version, told_apart
from models.port import Vector
from persistence.ports import TransactionScope, WaitingWork
from story_desk.domain.placement import PlacementError, PlacementStep
from story_desk.domain.story import Story


@final
@dataclass(frozen=True, slots=True)
class ReadyItem:
    """An item whose first sighting and evidence are both held and which belongs to no story yet."""

    sighting: ItemSeen
    """The first one, by the time of the sighting."""
    revision: int
    """The evidence's: which of the things its address has said this is."""
    title: UntrustedText
    text: UntrustedText
    readable: bool
    last_sighted_at: datetime
    """An item can be seen again before its evidence comes (a fetch that failed first)."""

    @classmethod
    def of(cls, sightings: Sequence[ItemSeen], evidence: Sequence[ItemEvidence]) -> "ReadyItem | None":
        """One item's sightings and evidence, in any order; ``None`` while either is missing."""
        if not sightings or not evidence:
            return None
        newest = max(evidence, key=lambda each: each.revision)
        return cls(
            sighting=min(sightings, key=lambda seen: (seen.sighted_at, seen.read_id)),
            revision=newest.revision,
            title=newest.title,
            text=newest.text,
            readable=newest.readable,
            last_sighted_at=max(seen.sighted_at for seen in sightings),
        )


class HeldItemRepository(Protocol):
    """Story desk's copy of ``items``: sightings and evidence held until an item can be placed."""

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
        """``held``: the ``(itemId, readId)`` natural key is already stored (rule 6)."""
        ...

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]: ...

    async def ready(self, item_id: ItemId, *, arriving: ItemSeen | ItemEvidence | None = None) -> ReadyItem | None:
        """``None`` while a half is missing or once the item has a story. ``arriving`` is the event in hand, counted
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

    async def save(self, story: Story) -> None:
        """Insert or update at ``story.version`` (S1). S2 makes it ``save(story, *, over: int | None) ->
        Literal["saved", "moved"]``: written only over the version it was read at."""
        ...


@final
@dataclass(frozen=True, slots=True)
class Near:
    """A story an item could belong to."""

    story_id: StoryId
    versions: tuple[frozenset[Version], ...]
    """The versions each title in it names, a set per title and never one set of them all: see :meth:`told_apart`."""

    def told_apart(self, named: Set[Version]) -> bool:
        """Whether a title naming ``named`` cannot be this story's news: one of its titles is about another version. One
        is enough. A story of ``1.2.304`` that a looser title (``1.2``) has joined is still not ``1.2.305``'s."""
        return any(told_apart(named, title) for title in self.versions)


class MeaningIndex(Protocol):
    """What an item is compared with: one vector and its titles' versions per story (S2). Its only owner."""

    async def nearest(self, vector: Vector, *, k: int, max_distance: float) -> tuple[Near, ...]:
        """The ``k`` stories nearest to ``vector``, the nearest first, none farther than ``max_distance``."""
        ...

    async def get(self, story_id: StoryId) -> Near | None:
        """``None`` for a story with no vector: one placed before there was an index, or without a model."""
        ...

    async def put(self, story_id: StoryId, vector: Vector, versions: tuple[frozenset[Version], ...]) -> None:
        """Insert or replace."""
        ...

    async def one_at_a_time(self) -> None:
        """Wait until no other transaction is placing an item, and keep others waiting until this one ends: what
        :meth:`nearest` answers afterwards holds until the commit. Taken before any story is written."""
        ...

    async def embedding_models(self) -> frozenset[str]:
        """The models the held vectors are from, for the check at start: vectors of two models cannot be compared."""
        ...


class StoryDeskScope(TransactionScope, Protocol):
    @property
    def held(self) -> HeldItemRepository: ...

    @property
    def stories(self) -> StoryRepository: ...

    @property
    def waiting(self) -> WaitingWork: ...


@final
@dataclass(frozen=True, slots=True)
class Placement:
    """What ``prepare`` decided for a ready item."""

    outcome: PlacementStep | PlacementError
    headline: CheckedLine | None
    """The new story's checked headline when ``outcome`` founds one."""


class Placer(Protocol):
    """Decides where a ready item goes, outside any transaction. S1: ``LinkPlacer`` (a held link is a sighting,
    else a new story headed by the cleaned title). S2: ``JudgedPlacer`` (meaning index, same-story and headline
    judges) replaces it; ``LinkPlacer`` is then deleted, not kept as a mode."""

    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement: ...
