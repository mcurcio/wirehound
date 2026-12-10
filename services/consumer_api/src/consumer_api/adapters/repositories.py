"""SQLAlchemy view repository and the transaction scope for the Consumer API."""

import logging
from typing import Final

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.line import CheckedLine
from consumer_api.adapters.tables import SHARED, ViewStoryRow
from consumer_api.domain.view import ViewStory, in_feed, viewed
from consumer_api.ports import FeedPage
from contracts.ids import StoryId
from contracts.internal.events import StoryChanged
from contracts.published import Lead
from persistence.ports import StoredReplies, UpsertResult
from persistence.sqlalchemy.repositories import SqlStoredReplies
from persistence.sqlalchemy.upsert import upsert_if_newer

_LOG: Final = logging.getLogger(__name__)
_LINE: Final = TypeAdapter(CheckedLine)


class SqlView:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        kept = viewed(story)
        return await upsert_if_newer(
            self._session,
            ViewStoryRow(
                story_id=kept.story_id,
                version=kept.version,
                headline=kept.headline,
                lead=kept.lead.model_dump(mode="json"),
                first_seen=kept.first_seen,
                last_seen=kept.last_seen,
            ),
        )

    async def feed(self, limit: int) -> FeedPage:
        """Reads rows until ``limit`` of them are ``in_feed``: that rule stays in the domain, never in a WHERE."""
        newest = select(ViewStoryRow).order_by(ViewStoryRow.last_seen.desc(), ViewStoryRow.story_id.desc())
        stories: list[ViewStory] = []
        rows = await self._session.stream_scalars(newest)
        try:
            async for row in rows:
                story = _story(row)
                if story is not None and in_feed(story):
                    stories.append(story)
                if len(stories) == limit:
                    break
        finally:
            await rows.close()
        return FeedPage.of(stories)


def _story(row: ViewStoryRow) -> ViewStory | None:
    """``None`` when the stored headline or link no longer passes its check (a release made it stricter): it is not
    published, and the rest of the feed still is."""
    try:
        return ViewStory(
            story_id=StoryId(row.story_id),
            version=row.version,
            headline=_LINE.validate_python(row.headline),
            lead=Lead.model_validate(row.lead),
            first_seen=row.first_seen,
            last_seen=row.last_seen,
        )
    except ValidationError:
        _LOG.warning("story %s left out of the feed: its headline or link no longer passes its check", row.story_id)
        return None


class SqlConsumerApiScope:
    def __init__(self, session: AsyncSession) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._view = SqlView(session)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def view(self) -> SqlView:
        return self._view
