"""SQLAlchemy repositories and the transaction scope for Story desk."""

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen
from models.port import Vector
from persistence.ports import StoredReplies, WaitingWork
from story_desk.domain.story import Story
from story_desk.ports import IndexMark, Nearest, ReadyItem


class SqlHeldItems:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
        raise NotImplementedError

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]:
        raise NotImplementedError

    async def ready(self, item_id: ItemId) -> ReadyItem | None:
        raise NotImplementedError


class SqlStories:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        raise NotImplementedError

    async def get(self, story_id: StoryId) -> Story | None:
        raise NotImplementedError

    async def save(self, story: Story) -> None:
        raise NotImplementedError


class PgVectorIndex:
    """Satisfies ``story_desk.ports.MeaningIndex`` (S2): pgvector, cosine distance, the column tagged with its model."""

    def __init__(self, session: AsyncSession, *, model: str) -> None:
        raise NotImplementedError

    async def nearest(self, vector: Vector, k: int) -> Nearest:
        raise NotImplementedError

    async def put(self, story_id: StoryId, vector: Vector) -> IndexMark:
        raise NotImplementedError


class SqlStoryDeskScope:
    """Satisfies ``story_desk.ports.StoryDeskScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int) -> None:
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
    def waiting(self) -> WaitingWork:
        raise NotImplementedError
