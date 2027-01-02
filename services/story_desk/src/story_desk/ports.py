"""Story desk's ports: its records (the source of truth: stories, subjects, the placement log, the judge versions it put
in force), the candidate finder built from them, and ``HeldItemRepository`` (an item's sighting and its evidence are
two events, so the first to come is kept until the other does)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, final

from checked_line.untrusted import UntrustedText, storable
from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle
from models.port import Vector
from persistence.ports import Parked, TransactionScope, Trigger, WaitingWork
from primitives.fingerprint import Fingerprint
from sameness.readings import ReportReading, StoryReading, SubjectChoice, SubjectId, SubjectReading
from sameness.tasks import Verdict
from sameness.version import JudgeVersion, VersionFingerprint
from story_desk.domain.headline import WordsReading
from story_desk.domain.placement import IndexMark, ItemRevisionRef, PlacementId, PlacementRecord
from story_desk.domain.story import Story
from story_desk.domain.titles import newest_title, titles_since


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

    @property
    def item_id(self) -> ItemId:
        return self.evidence.item_id

    @property
    def revision(self) -> ItemRevisionRef:
        return ItemRevisionRef(self.evidence.item_id, self.evidence.revision)

    @property
    def title(self) -> UntrustedText:
        """The one its news goes by, which a headline is made from without a judge's: the newest that says something."""
        return newest_title(self.evidence)

    def reading(self) -> ReportReading:
        """What the judge reads of it: every title, the newest first (``titles.titles_since``); the page's text when it
        could be read, else the newest source title's excerpt; ``seen`` = ``last_sighted_at``."""
        named = self.evidence.source_titles
        newest = max(range(len(named)), key=lambda place: named[place].since, default=None)
        excerpt = None if newest is None else self.excerpts[newest]
        return ReportReading(
            titles=tuple(title for _, title in titles_since(self.evidence)),
            text=self.evidence.text if self.evidence.readable else excerpt,
            readable=self.evidence.readable,
            seen=self.last_sighted_at,
        )

    def words_reading(self) -> WordsReading:
        """What the headline judge reads of it: :meth:`reading`, with the page's text cut at the headline judge's own
        length."""
        return WordsReading.of(self.reading(), self.evidence.text)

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

    async def ready(self, item_id: ItemId) -> ReadyItem | None:
        """``None`` while a half is missing; once a story holds the item at the newest evidence's revision or a later
        one; or when the waiting work of the newest revision (``ItemRevisionRef.subject``) is lost: it was given up,
        and only a newer revision is placed again. A held sighting or evidence that no longer passes its check does
        not count (logged, counted)."""
        ...

    async def next_untried(self, *, seen_since: datetime | None) -> ReadyItem | None:
        """Of the items :meth:`ready` answers whose newest revision is as good as never tried, the one first seen last:
        it has no waiting work, or it waits because the models were ``unavailable`` and they have placed another item
        since (``ModelAnswers``). While they answer nobody such an item waits behind the others, so none holds them up;
        once they answer again the newest comes first. However old an item is, it is answered once nothing newer is
        left, unless ``seen_since`` is given: then only items first seen since."""
        ...

    async def longest_waiting(self, trigger: Trigger, *, seen_since: datetime | None) -> Parked | None:
        """The item revision waiting for ``trigger`` that was tried longest ago (as ``WaitingWork.oldest``); with
        ``seen_since``, of items first seen since only."""
        ...


@final
@dataclass(frozen=True, slots=True)
class KeptVerdict:
    placement_id: PlacementId
    """The one it was asked under."""
    question: Fingerprint
    """Names all that the judge was asked (``app.placing``): it answers that question only."""
    verdict: Verdict


class VerdictRepository(Protocol):
    """The judge's answer about an item revision not placed yet, one each: paid for, so kept until it is carried out."""

    async def kept(self, revision: ItemRevisionRef) -> KeptVerdict | None:
        """``None`` also for one that can no longer be read (logged, counted): the judge is asked again."""
        ...

    async def keep(self, revision: ItemRevisionRef, verdict: KeptVerdict) -> None:
        """Insert or replace."""
        ...

    async def forget(self, item_id: ItemId) -> None:
        """The item is placed: every verdict kept of its revisions goes."""
        ...


class InHand(Protocol):
    """The item revision being placed now, by ``ItemRevisionRef.subject``: one at most. Written before its models are
    asked, so whatever ends the try, the next one knows."""

    async def left(self) -> str | None:
        """The one a try took and did not put down."""
        ...

    async def take(self, subject: str) -> None: ...

    async def put_down(self) -> None:
        """The try has ended and said how."""
        ...


class StoryRepository(Protocol):
    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        """The story holding this item's newest placed revision."""
        ...

    async def get(self, story_id: StoryId) -> Story | None:
        """``None`` for a story not held, or held with a headline, link or reading that no longer passes its check
        (logged, counted). Read afresh, never from the session's memory."""
        ...

    async def readings(self, story_ids: Sequence[StoryId]) -> tuple[StoryReading, ...]:
        """Each held story as the judge reads it (``story.reading_of`` with its subjects' names), in the order given;
        a story :meth:`get` would not answer is left out."""
        ...

    async def save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]:
        """Write ``story`` (its row, its members, its subject links) over the revision it was read at, ``None`` for one
        not held yet. ``moved``: another transaction has written it since, and nothing is changed."""
        ...


class SubjectRepository(Protocol):
    async def readings(self, subject_ids: Sequence[SubjectId]) -> tuple[SubjectReading, ...]:
        """Each held subject with its name and aliases, in the order given; unknown ids are left out."""
        ...

    async def apply(
        self, choices: Sequence[SubjectChoice], *, under: Fingerprint, new_id: Callable[[], SubjectId]
    ) -> tuple[SubjectId, ...]:
        """Carry out the judge's choices, stamped with the guide ``under``: a new subject per ``NewSubject`` (its id
        from ``new_id``), an alias added per ``KnownSubject`` with one it does not have yet. Decides nothing. Answers
        the subjects named, in order, each once."""
        ...


class PlacementLog(Protocol):
    """Only added to. Its order (``position``) is what an ``IndexMark`` points into."""

    async def one_at_a_time(self) -> None:
        """Wait until no other transaction is committing a placement, and keep others waiting until this one ends. Taken
        before any story is written, so a finder's re-check holds until the commit."""
        ...

    async def append(self, record: PlacementRecord) -> Literal["added", "held"]:
        """``held``: a record with this ``placement_id`` is stored already; nothing changes."""
        ...

    async def is_empty(self) -> bool:
        """No record yet: the store eval runs only on a store that answers ``True``."""
        ...


class JudgeVersions(Protocol):
    """The version archive (every version Story desk put in force, by fingerprint, only added to) and the versions in
    force (one row per start, only added to)."""

    async def archive(self, version: JudgeVersion) -> Literal["added", "held"]: ...

    async def put_in_force(self, version: VersionFingerprint) -> None:
        """Record that this process places under ``version`` from now on. The version is archived already."""
        ...


@final
@dataclass(frozen=True, slots=True)
class Candidates:
    """A finder's answer: ids only. What the judge reads of them comes from the records, never from the finder."""

    stories: tuple[StoryId, ...]
    """Nearest in meaning first, then those sharing a subject the report names; each once."""
    subjects: tuple[SubjectId, ...]
    """Known subjects whose name or an alias the report contains."""
    mark: IndexMark
    finder: Fingerprint
    nearest: float | None
    """How far the first of ``stories`` is from the report (cosine distance) when meaning found it; ``None`` when none
    was found by meaning."""


class CandidateFinder(Protocol):
    """Finds the stories a report may belong to, and the known subjects it names. Built from the records, rebuildable,
    never a source of fact; the only part a store choice changes (tables now, a graph library measured at M4). Given
    within a transaction: it reads, and keeps its projection current, in the transaction of the scope it belongs to."""

    @property
    def fingerprint(self) -> Fingerprint:
        """Of its adapter, its embedding model and its settings."""
        ...

    async def candidates(self, report: ReportReading, vector: Vector | None) -> Candidates:
        """``vector``: the report's (``None``: it says nothing, and only subjects are searched)."""
        ...

    async def still_holds(self, report: ReportReading, vector: Vector | None, answer: Candidates) -> bool:
        """Under ``PlacementLog.one_at_a_time``: whether :meth:`candidates` would answer the same stories and subjects
        now. ``False`` sends the item back to be judged again (``Stale``); two near-duplicates placed together still
        make one story, and a placement elsewhere disturbs nobody."""
        ...

    async def recorded(self, story_id: StoryId, lead_vector: Vector) -> None:
        """Keep the projection current with a story's lead vector: on founding, and when the lead's first readable
        revision joins. Insert or replace."""
        ...

    async def embedding_models(self) -> frozenset[str]:
        """The models its vectors are from, for the check at start: vectors of two models cannot be compared."""
        ...


class ModelAnswers(Protocol):
    """When the models last placed an item: what tells an endpoint that is down from an item revision it gives no
    answer for. An item that joined with the judge not asked does not count. Kept with the records, because several
    pods place items."""

    async def note(self) -> None:
        """They have placed an item."""
        ...

    async def since_tried(self, subject: str) -> bool:
        """Whether they have placed one since the waiting ``subject`` was last tried; ``False`` for one that does not
        wait yet."""
        ...


class StoryDeskScope(TransactionScope, Protocol):
    @property
    def held(self) -> HeldItemRepository: ...

    @property
    def verdicts(self) -> VerdictRepository: ...

    @property
    def in_hand(self) -> InHand: ...

    @property
    def stories(self) -> StoryRepository: ...

    @property
    def subjects(self) -> SubjectRepository: ...

    @property
    def placements(self) -> PlacementLog: ...

    @property
    def versions(self) -> JudgeVersions: ...

    @property
    def finder(self) -> CandidateFinder: ...

    @property
    def waiting(self) -> WaitingWork: ...

    @property
    def answers(self) -> ModelAnswers: ...
