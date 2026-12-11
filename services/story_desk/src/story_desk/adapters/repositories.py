"""SQLAlchemy repositories and the transaction scope for Story desk."""

from functools import partial
from typing import Final, Literal

from pydantic import TypeAdapter
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText, storable
from contracts.ids import Host, ItemId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, Member
from contracts.published import Lead
from models.port import Vector
from persistence.ports import StoredReplies, WaitingWork
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.stored import rechecked
from persistence.sqlalchemy.upsert import upsert_if_newer
from story_desk.adapters.tables import SHARED, HeldEvidenceRow, HeldSightingRow, MemberRow, StoryRow
from story_desk.domain.story import Story
from story_desk.domain.versions import Version
from story_desk.ports import Near, ReadyItem

_LINE: Final = TypeAdapter(CheckedLine)
"""A stored headline is checked again on every read."""
_LINK: Final = TypeAdapter(CheckedLink)


class SqlHeldItems:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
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
        if added.scalar_one_or_none() is None:
            return "held"
        others = exists().where(row.item_id == sighting.item_id, row.read_id != sighting.read_id)
        return "again" if (await self._session.execute(select(others))).scalar_one() else "first"

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]:
        written = await upsert_if_newer(
            self._session,
            HeldEvidenceRow(
                item_id=evidence.item_id,
                version=evidence.revision,
                source_title=storable(evidence.source_title.untrusted_str()),
                source_title_since=evidence.source_title_since,
                title=storable(evidence.title.untrusted_str()),
                text=storable(evidence.text.untrusted_str()),
                readable=evidence.readable,
                fetched_at=evidence.fetched_at,
            ),
        )
        return "newer" if written == "applied" else "stale"

    async def ready(self, item_id: ItemId, *, arriving: ItemSeen | ItemEvidence | None = None) -> ReadyItem | None:
        placed = select(exists().where(MemberRow.item_id == item_id))
        if (await self._session.execute(placed)).scalar_one():
            return None
        rows = await self._session.scalars(select(HeldSightingRow).where(HeldSightingRow.item_id == item_id))
        read = [rechecked(f"sighting {row.read_id} of item {item_id}", partial(_sighting, row)) for row in rows]
        sightings = [sighting for sighting in read if sighting is not None]
        evidence = [
            _evidence(row)
            for row in await self._session.scalars(select(HeldEvidenceRow).where(HeldEvidenceRow.item_id == item_id))
        ]
        match arriving:
            case ItemSeen():
                sightings.append(arriving)
            case ItemEvidence():
                evidence.append(arriving)
            case None:
                pass
        return ReadyItem.of(sightings, evidence)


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
            "source_title": row.source_title,
            "source_title_since": row.source_title_since,
            "title": row.title,
            "text": row.text,
            "readable": row.readable,
            "fetched_at": row.fetched_at,
        }
    )


def _story(row: StoryRow) -> Story:
    return Story(
        story_id=StoryId(row.story_id),
        version=row.version,
        follows=None if row.follows is None else StoryId(row.follows),
        headline=_LINE.validate_python(row.headline),
        lead=Lead.model_validate(row.lead),
        lead_item_id=ItemId(row.lead_item_id),
        members=tuple(
            Member(
                item_id=ItemId(member.item_id),
                revision=member.revision,
                readable=member.readable,
                source_id=SourceId(member.source_id),
                publisher=Host(member.publisher),
                link=_LINK.validate_python(member.link),
            )
            for member in row.members
        ),
        first_seen=row.first_seen,
        last_seen=row.last_seen,
    )


class SqlStories:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        held = (
            select(MemberRow.story_id).where(MemberRow.item_id == item_id).order_by(MemberRow.revision.desc()).limit(1)
        )
        story_id = (await self._session.execute(held)).scalar_one_or_none()
        return None if story_id is None else StoryId(story_id)

    async def get(self, story_id: StoryId) -> Story | None:
        row = await self._session.get(StoryRow, story_id)
        return None if row is None else rechecked(f"story {story_id}", lambda: _story(row))

    async def save(self, story: Story) -> None:
        await self._session.merge(
            StoryRow(
                story_id=story.story_id,
                version=story.version,
                follows=story.follows,
                headline=story.headline,
                lead=story.lead.model_dump(mode="json"),
                lead_item_id=story.lead_item_id,
                first_seen=story.first_seen,
                last_seen=story.last_seen,
                members=[
                    MemberRow(
                        story_id=story.story_id,
                        item_id=member.item_id,
                        revision=member.revision,
                        readable=member.readable,
                        source_id=member.source_id,
                        publisher=member.publisher,
                        link=member.link,
                    )
                    for member in story.members
                ],
            )
        )


class PgVectorIndex:
    """Satisfies ``story_desk.ports.MeaningIndex`` (S2): pgvector, cosine distance, the column tagged with its model."""

    def __init__(self, session: AsyncSession, *, model: str) -> None:
        raise NotImplementedError

    async def nearest(self, vector: Vector, *, k: int, max_distance: float) -> tuple[Near, ...]:
        raise NotImplementedError

    async def get(self, story_id: StoryId) -> Near | None:
        raise NotImplementedError

    async def put(self, story_id: StoryId, vector: Vector, versions: tuple[frozenset[Version], ...]) -> None:
        raise NotImplementedError

    async def one_at_a_time(self) -> None:
        raise NotImplementedError

    async def embedding_models(self) -> frozenset[str]:
        raise NotImplementedError


class SqlStoryDeskScope:
    """Satisfies ``story_desk.ports.StoryDeskScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._held = SqlHeldItems(session)
        self._stories = SqlStories(session)
        self._waiting = SqlWaitingWork(session, SHARED, max_attempts=waiting_max_attempts)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def held(self) -> SqlHeldItems:
        return self._held

    @property
    def stories(self) -> SqlStories:
        return self._stories

    @property
    def waiting(self) -> WaitingWork:
        return self._waiting
