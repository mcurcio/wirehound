"""SQLAlchemy repositories and the transaction scope for Story desk: the records (stories, subjects, the placement
log, the judge versions), the held items and when the models last answered. Every rule that lives in SQL is tested on
Postgres only; no fake repeats it."""

from collections.abc import Callable, Sequence
from typing import Final, Literal

from pydantic import TypeAdapter
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText, storable
from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen
from persistence.ports import StoredReplies, WaitingWork
from persistence.sqlalchemy.audit import restamped
from persistence.sqlalchemy.upsert import upsert_if_newer
from primitives.fingerprint import Fingerprint
from sameness.readings import StoryReading, SubjectChoice, SubjectId, SubjectReading
from sameness.version import JudgeVersion, VersionFingerprint
from story_desk.adapters.finder import FinderSettings, TablesFinder
from story_desk.adapters.tables import (
    SHARED,
    HeldEvidenceRow,
    HeldSightingRow,
    ModelAnswersRow,
)
from story_desk.domain.placement import PlacementRecord
from story_desk.domain.story import Story
from story_desk.ports import ReadyItem

_LINE: Final = TypeAdapter(CheckedLine)
"""A stored headline or summary line is checked again on every read."""
_LINK: Final = TypeAdapter(CheckedLink)


class SqlHeldItems:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["new", "held"]:
        row = HeldSightingRow
        added = await self._session.execute(
            insert(row)
            .values(
                item_id=sighting.item_id,
                read_id=sighting.read_id,
                link=sighting.link,
                source_id=sighting.source_id,
                publisher=sighting.publisher,
                title=storable(sighting.title.untrusted_str()),
                excerpt=_stored(sighting.excerpt),
                sighted_at=sighting.sighted_at,
                published_at=sighting.published_at,
            )
            .on_conflict_do_nothing()
            .returning(row.read_id)
        )
        return "held" if added.scalar_one_or_none() is None else "new"

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]:
        written = await upsert_if_newer(
            self._session,
            HeldEvidenceRow(
                item_id=evidence.item_id,
                version=evidence.revision,
                source_titles=[
                    each.model_dump(mode="json") | {"title": _stored(each.title)} for each in evidence.source_titles
                ],
                title=storable(evidence.title.untrusted_str()),
                title_since=evidence.title_since,
                text=storable(evidence.text.untrusted_str()),
                readable=evidence.readable,
            ),
        )
        return "newer" if written == "applied" else "stale"

    async def ready(self, item_id: ItemId, *, arriving: ItemSeen | ItemEvidence | None = None) -> ReadyItem | None:
        """``story_desk.ports.HeldItemRepository.ready``; the lost check joins the shared ``waiting_work`` table on
        ``ItemRevisionRef.subject``."""
        raise NotImplementedError


def _stored(text: UntrustedText | None) -> str | None:
    return None if text is None else storable(text.untrusted_str())


def _sighting(row: HeldSightingRow) -> ItemSeen:
    """Decoded like the event it came as, so the link is checked again."""
    return ItemSeen.model_validate(
        {
            "item_id": row.item_id,
            "read_id": row.read_id,
            "link": row.link,
            "source_id": row.source_id,
            "publisher": row.publisher,
            "title": row.title,
            "excerpt": row.excerpt,
            "sighted_at": row.sighted_at,
            "published_at": row.published_at,
        }
    )


def _evidence(row: HeldEvidenceRow) -> ItemEvidence:
    return ItemEvidence.model_validate(
        {
            "item_id": row.item_id,
            "revision": row.version,
            "source_titles": row.source_titles,
            "title": row.title,
            "title_since": row.title_since,
            "text": row.text,
            "readable": row.readable,
        }
    )


class SqlStories:
    """Satisfies ``story_desk.ports.StoryRepository``. ``save`` writes the row over ``over`` (``UPDATE ... WHERE
    version = over``, or ``INSERT ... ON CONFLICT DO NOTHING``), then the members and subject links that changed."""

    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        raise NotImplementedError

    async def get(self, story_id: StoryId) -> Story | None:
        raise NotImplementedError

    async def readings(self, story_ids: Sequence[StoryId]) -> tuple[StoryReading, ...]:
        raise NotImplementedError

    async def save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]:
        raise NotImplementedError


class SqlSubjects:
    """Satisfies ``story_desk.ports.SubjectRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def readings(self, subject_ids: Sequence[SubjectId]) -> tuple[SubjectReading, ...]:
        raise NotImplementedError

    async def apply(
        self, choices: Sequence[SubjectChoice], *, under: Fingerprint, new_id: Callable[[], SubjectId]
    ) -> tuple[SubjectId, ...]:
        raise NotImplementedError


_PLACING: Final = (0x6E65_7773, 1)
"""The advisory lock of :meth:`SqlPlacementLog.one_at_a_time` (PR 2's, moved from the meaning index). Two numbers:
those locks share no key with the ones of one number that the unit of work takes for a subject."""


class SqlPlacementLog:
    """Satisfies ``story_desk.ports.PlacementLog``: ``placements``, insert only."""

    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def one_at_a_time(self) -> None:
        """``pg_advisory_xact_lock`` on :data:`_PLACING`."""
        raise NotImplementedError

    async def append(self, record: PlacementRecord) -> Literal["added", "held"]:
        raise NotImplementedError

    async def is_empty(self) -> bool:
        raise NotImplementedError


class SqlJudgeVersions:
    """Satisfies ``story_desk.ports.JudgeVersions``: ``judge_versions`` and ``versions_in_force``, insert only."""

    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def archive(self, version: JudgeVersion) -> Literal["added", "held"]:
        raise NotImplementedError

    async def put_in_force(self, version: VersionFingerprint) -> None:
        raise NotImplementedError


class SqlModelAnswers:
    """Satisfies ``story_desk.ports.ModelAnswers``. Both times it compares are the database's."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def note(self) -> None:
        noted = insert(ModelAnswersRow).values(name="placed")
        await self._session.execute(
            noted.on_conflict_do_update(index_elements=[ModelAnswersRow.name], set_=restamped(noted))
        )

    async def since_tried(self, subject: str) -> bool:
        waiting = SHARED.waiting_work.c
        since = exists().where(waiting.subject == subject, ModelAnswersRow.updated_at > waiting.updated_at)
        return bool(await self._session.scalar(select(since)))


class SqlStoryDeskScope:
    """Satisfies ``story_desk.ports.StoryDeskScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int, finder: FinderSettings) -> None:
        raise NotImplementedError

    @property
    def replies(self) -> StoredReplies:
        raise NotImplementedError

    @property
    def held(self) -> SqlHeldItems:
        raise NotImplementedError

    @property
    def stories(self) -> SqlStories:
        raise NotImplementedError

    @property
    def subjects(self) -> SqlSubjects:
        raise NotImplementedError

    @property
    def placements(self) -> SqlPlacementLog:
        raise NotImplementedError

    @property
    def versions(self) -> SqlJudgeVersions:
        raise NotImplementedError

    @property
    def finder(self) -> TablesFinder:
        raise NotImplementedError

    @property
    def waiting(self) -> WaitingWork:
        raise NotImplementedError

    @property
    def answers(self) -> SqlModelAnswers:
        raise NotImplementedError
