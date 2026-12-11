"""SQLAlchemy repositories and the transaction scope for Story desk."""

import logging
from functools import partial
from typing import Final, Literal

from pydantic import TypeAdapter
from sqlalchemy import case, exists, func, select, update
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
from persistence.sqlalchemy.audit import restamped
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.stored import rechecked
from persistence.sqlalchemy.upsert import upsert_if_newer
from story_desk.adapters.tables import (
    SHARED,
    HeldEvidenceRow,
    HeldSightingRow,
    MemberRow,
    ModelAnswersRow,
    StoryRow,
    StoryVectorRow,
)
from story_desk.domain.story import Story
from story_desk.domain.versions import Version
from story_desk.ports import ReadyItem

_LOG: Final = logging.getLogger(__name__)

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
        item = ReadyItem.of(sightings, evidence)
        if item is None:
            return None
        told = select(func.max(MemberRow.revision)).where(MemberRow.item_id == item_id)
        in_a_story: int | None = (await self._session.execute(told)).scalar_one()
        return None if in_a_story is not None and in_a_story >= item.evidence.revision else item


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


def _story(row: StoryRow) -> Story:
    return Story(
        story_id=StoryId(row.story_id),
        version=row.version,
        follows=None if row.follows is None else StoryId(row.follows),
        headline=_LINE.validate_python(row.headline),
        summary=tuple(_LINE.validate_python(line) for line in row.summary),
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
        versions=tuple(frozenset(Version(version) for version in title) for title in row.versions),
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
        # Read afresh each time: the session would hand out the row it knows, which another transaction may have moved.
        held = select(StoryRow).where(StoryRow.story_id == story_id).execution_options(populate_existing=True)
        row = (await self._session.scalars(held)).one_or_none()
        return None if row is None else rechecked(f"story {story_id}", lambda: _story(row))

    async def save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]:
        row = StoryRow
        values = {
            "version": story.version,
            "follows": story.follows,
            "headline": story.headline,
            "summary": list(story.summary),
            "lead": story.lead.model_dump(mode="json"),
            "lead_item_id": story.lead_item_id,
            "versions": [sorted(title) for title in story.versions],
            "first_seen": story.first_seen,
            "last_seen": story.last_seen,
        }
        written = await self._session.execute(
            insert(row).values(story_id=story.story_id, **values).on_conflict_do_nothing().returning(row.story_id)
            if over is None
            else update(row)
            .where(row.story_id == story.story_id, row.version == over)
            .values(**values)
            .returning(row.story_id)
            .execution_options(synchronize_session=False)
        )
        if written.scalar_one_or_none() is None:
            return "moved"
        known = select(MemberRow.item_id, MemberRow.revision).where(MemberRow.story_id == story.story_id)
        held = {row.item_id: row.revision for row in await self._session.execute(known)}
        for member in story.members:
            if held.get(member.item_id) != member.revision:
                await self._put_member(story.story_id, member)
        return "saved"

    async def _put_member(self, story_id: StoryId, member: Member) -> None:
        put = insert(MemberRow).values(
            story_id=story_id,
            item_id=member.item_id,
            revision=member.revision,
            readable=member.readable,
            source_id=member.source_id,
            publisher=member.publisher,
            link=member.link,
        )
        said = {name: put.excluded[name] for name in ("revision", "readable")}
        await self._session.execute(
            put.on_conflict_do_update(
                index_elements=[MemberRow.story_id, MemberRow.item_id], set_=said | restamped(put)
            )
        )


_PLACING: Final = (0x6E65_7773, 1)
"""The advisory lock of :meth:`PgVectorIndex.one_at_a_time`. Two numbers: those locks share no key with the ones of one
number that the unit of work takes for a subject."""


class PgVectorIndex:
    """Satisfies ``story_desk.ports.MeaningIndex``: pgvector, cosine distance, each vector tagged with its ``model``.

    Every held story is compared: an approximate index would need vectors of one fixed length, and could miss one."""

    def __init__(self, session: AsyncSession, *, model: str) -> None:
        self._session = session
        self._model = model

    async def nearest(self, vector: Vector, *, k: int, max_distance: float) -> tuple[StoryId, ...]:
        row = StoryVectorRow
        comparable = func.vector_dims(row.vector) == len(vector)
        if await self._session.scalar(select(exists().where(row.model == self._model, ~comparable))):
            _LOG.warning(
                "stories with a vector of another length than %s's %s now are not compared: the endpoint has another "
                "model under that name",
                self._model,
                len(vector),
            )
        # A distance between two lengths is an error, and only CASE says what is worked out first.
        distance = case((comparable, row.vector.cosine_distance(list(vector))))
        near = await self._session.scalars(
            select(row.story_id)
            .where(row.model == self._model, distance <= max_distance)
            .order_by(distance, row.story_id)
            .limit(k)
        )
        return tuple(StoryId(each) for each in near)

    async def get(self, story_id: StoryId) -> Vector | None:
        row = StoryVectorRow
        held = await self._session.scalar(select(row.vector).where(row.story_id == story_id, row.model == self._model))
        return None if held is None else tuple(held)

    async def put(self, story_id: StoryId, vector: Vector) -> None:
        kept = insert(StoryVectorRow).values(story_id=story_id, vector=list(vector), model=self._model)
        replaced = {name: kept.excluded[name] for name in ("vector", "model")}
        await self._session.execute(
            kept.on_conflict_do_update(index_elements=[StoryVectorRow.story_id], set_=replaced | restamped(kept))
        )

    async def one_at_a_time(self) -> None:
        await self._session.execute(select(func.pg_advisory_xact_lock(*_PLACING)))

    async def embedding_models(self) -> frozenset[str]:
        return frozenset(await self._session.scalars(select(StoryVectorRow.model).distinct()))


class SqlModelAnswers:
    """Satisfies ``story_desk.ports.ModelAnswers``. Both times it compares are the database's."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def note(self) -> None:
        noted = insert(ModelAnswersRow).values(name="placed")
        await self._session.execute(
            noted.on_conflict_do_update(index_elements=[ModelAnswersRow.name], set_=restamped(noted))
        )

    async def since_tried(self, item_id: ItemId) -> bool:
        waiting = SHARED.waiting_work.c
        since = exists().where(waiting.subject == item_id, ModelAnswersRow.updated_at > waiting.updated_at)
        return bool(await self._session.scalar(select(since)))


class SqlStoryDeskScope:
    """Satisfies ``story_desk.ports.StoryDeskScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int, embed_model: str) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._held = SqlHeldItems(session)
        self._stories = SqlStories(session)
        self._index = PgVectorIndex(session, model=embed_model)
        self._answers = SqlModelAnswers(session)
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
    def index(self) -> PgVectorIndex:
        return self._index

    @property
    def waiting(self) -> WaitingWork:
        return self._waiting

    @property
    def answers(self) -> SqlModelAnswers:
        return self._answers
