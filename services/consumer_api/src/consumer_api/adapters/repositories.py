"""SQLAlchemy view repository and the transaction scope for the Consumer API."""

from dataclasses import replace
from typing import Final

from pydantic import TypeAdapter
from sqlalchemy import delete, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from checked_line.line import CheckedLine
from consumer_api.adapters.tables import SHARED, GoneStoryRow, ViewStoryRow
from consumer_api.domain.view import FoldedIn, ViewStory, in_feed, viewed
from consumer_api.ports import FeedPage, Told
from contracts.ids import StoryId
from contracts.internal.events import StoryChanged, StoryGone
from contracts.published import Lead, StoryPicture, Summary
from persistence.ports import StoredReplies, UpsertResult
from persistence.sqlalchemy.repositories import SqlStoredReplies
from persistence.sqlalchemy.stored import rechecked
from persistence.sqlalchemy.upsert import upsert_if_newer

_LINE: Final = TypeAdapter(CheckedLine)
_FOLDED_IN: Final = TypeAdapter(tuple[FoldedIn, ...])


class SqlView:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        gone = select(GoneStoryRow.version).where(GoneStoryRow.story_id == story.story_id)
        held = (await self._session.execute(gone)).scalar_one_or_none()
        if held is not None and held >= story.revision:
            return "stale"
        kept = viewed(story)
        return await upsert_if_newer(
            self._session,
            ViewStoryRow(
                story_id=kept.story_id,
                version=kept.revision,
                headline=kept.headline,
                lead=kept.lead.model_dump(mode="json"),
                first_seen=kept.first_seen,
                follows=kept.follows,
                summary=None if kept.summary is None else kept.summary.model_dump(mode="json"),
                folded_in=[{"link": other.link, "publisher": other.publisher} for other in kept.folded_in],
                told_at=kept.told_at,
                pictures=[picture.model_dump(mode="json") for picture in kept.pictures],
            ),
        )

    async def apply_gone(self, gone: StoryGone) -> UpsertResult:
        written = await upsert_if_newer(
            self._session, GoneStoryRow(story_id=gone.story_id, version=gone.revision, merged_into=gone.into)
        )
        if written == "applied":
            await self._session.execute(
                delete(ViewStoryRow)
                .where(ViewStoryRow.story_id == gone.story_id, ViewStoryRow.version < gone.revision)
                .execution_options(synchronize_session=False)
            )
        return written

    async def told_after(self, after: Told, limit: int) -> tuple[ViewStory, ...]:
        """Keyset by ``(told_at, story_id)``; ``in_feed`` stays in the domain, as for :meth:`feed`."""
        later = (
            select(ViewStoryRow)
            .where(
                tuple_(ViewStoryRow.told_at, ViewStoryRow.story_id)
                > tuple_(literal(after.told_at), literal(after.story_id))
            )
            .order_by(ViewStoryRow.told_at, ViewStoryRow.story_id)
        )
        stories: list[ViewStory] = []
        rows = await self._session.stream_scalars(later)
        try:
            async for row in rows:
                story = _story(row, None)
                if story is not None and in_feed(story):
                    stories.append(story)
                if len(stories) == limit:
                    break
        finally:
            await rows.close()
        return tuple(stories)

    async def feed(self, limit: int) -> FeedPage:
        """Reads rows until ``limit`` of them are ``in_feed``: that rule stays in the domain, never in a WHERE."""
        followed = aliased(ViewStoryRow)
        newest = (
            select(ViewStoryRow, followed.headline)
            .outerjoin(followed, ViewStoryRow.follows == followed.story_id)
            .order_by(ViewStoryRow.first_seen.desc(), ViewStoryRow.story_id.desc())
        )
        stories: list[ViewStory] = []
        rows = await self._session.stream(newest)
        try:
            async for row, earlier in rows:
                story = _story(row, earlier)
                if story is not None and in_feed(story):
                    stories.append(story)
                if len(stories) == limit:
                    break
        finally:
            await rows.close()
        return FeedPage.of(stories)


def _story(row: ViewStoryRow, earlier: str | None) -> ViewStory | None:
    """``None`` when a stored line or link no longer passes its check: it is not published, and the rest of the feed
    still is. When only the headline of the story it follows does not, the story is published without it."""
    story = rechecked(
        f"story {row.story_id}",
        lambda: ViewStory(
            story_id=StoryId(row.story_id),
            revision=row.version,
            headline=_LINE.validate_python(row.headline),
            lead=Lead.model_validate(row.lead),
            first_seen=row.first_seen,
            follows=None if row.follows is None else StoryId(row.follows),
            summary=None if row.summary is None else Summary.model_validate(row.summary),
            folded_in=_FOLDED_IN.validate_python(row.folded_in),
            told_at=row.told_at,
            pictures=tuple(StoryPicture.model_validate(each) for each in row.pictures),
        ),
    )
    if story is None or earlier is None:
        return story
    return replace(story, earlier=rechecked(f"story {row.follows}", lambda: _LINE.validate_python(earlier)))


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
