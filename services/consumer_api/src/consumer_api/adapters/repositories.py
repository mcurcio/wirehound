"""SQLAlchemy view repository and the transaction scope for the Consumer API."""

from sqlalchemy.ext.asyncio import AsyncSession

from consumer_api.ports import FeedPage
from contracts.internal.events import StoryChanged
from persistence.ports import StoredReplies, UpsertResult


class SqlView:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        raise NotImplementedError

    async def feed(self, limit: int) -> FeedPage:
        raise NotImplementedError


class SqlConsumerApiScope:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    @property
    def replies(self) -> StoredReplies:
        raise NotImplementedError

    @property
    def view(self) -> SqlView:
        raise NotImplementedError
