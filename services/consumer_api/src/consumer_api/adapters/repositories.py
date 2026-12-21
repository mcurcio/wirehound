"""SQLAlchemy view repository and the transaction scope for the Consumer API."""

from dataclasses import replace
from typing import Final

from pydantic import TypeAdapter
from sqlalchemy import delete, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from checked_line.line import CheckedLine
from consumer_api.adapters.tables import SHARED, GoneStoryRow, VerdictRow, ViewStoryRow
from consumer_api.domain.view import FoldedIn, ViewStory, in_feed, kept, viewed
from consumer_api.ports import FeedPage, Told
from contracts.ids import StoryId
from contracts.internal.events import StoryChanged, StoryGone, StoryJudged
from contracts.published import Lead, StoryPicture, Summary, Verdict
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

    async def apply_verdict(self, judged: StoryJudged) -> UpsertResult:
        return await upsert_if_newer(
            self._session,
            VerdictRow(
                story_id=judged.story_id,
                version=judged.seq,
                outcome=judged.outcome,
                story_version=judged.story_version,
                profile_version=judged.profile_version,
                score=judged.score,
                matched=list(judged.matched),
                reason=judged.reason,
                judged_at=judged.judged_at,
            ),
        )

    async def told_after(self, after: Told, limit: int, *, kept_only: bool = False) -> tuple[ViewStory, ...]:
        """Keyset by ``(told_at, story_id)``; ``in_feed`` and ``kept`` stay in the domain, as for :meth:`feed`."""
        later = (
            select(ViewStoryRow, VerdictRow)
            .outerjoin(VerdictRow, VerdictRow.story_id == ViewStoryRow.story_id)
            .where(
                tuple_(ViewStoryRow.told_at, ViewStoryRow.story_id)
                > tuple_(literal(after.told_at), literal(after.story_id))
            )
            .order_by(ViewStoryRow.told_at, ViewStoryRow.story_id)
        )
        stories: list[ViewStory] = []
        rows = await self._session.stream(later)
        try:
            async for row, verdict in rows:
                story = _story(row, None, verdict)
                if story is not None and in_feed(story) and (kept(story) or not kept_only):
                    stories.append(story)
                if len(stories) == limit:
                    break
        finally:
            await rows.close()
        return tuple(stories)

    async def story(self, story_id: StoryId) -> ViewStory | None:
        one = (
            select(ViewStoryRow, VerdictRow)
            .outerjoin(VerdictRow, VerdictRow.story_id == ViewStoryRow.story_id)
            .where(ViewStoryRow.story_id == story_id)
        )
        found = (await self._session.execute(one)).one_or_none()
        if found is None:
            return None
        story = _story(found[0], None, found[1])
        return story if story is not None and in_feed(story) else None

    async def feed(self, limit: int, *, kept_only: bool = False) -> FeedPage:
        """Reads rows until ``limit`` of them are ``in_feed`` (and ``kept``): those rules stay in the domain, never in
        a WHERE."""
        followed = aliased(ViewStoryRow)
        newest = (
            select(ViewStoryRow, followed.headline, VerdictRow)
            .outerjoin(followed, ViewStoryRow.follows == followed.story_id)
            .outerjoin(VerdictRow, VerdictRow.story_id == ViewStoryRow.story_id)
            .order_by(ViewStoryRow.first_seen.desc(), ViewStoryRow.story_id.desc())
        )
        stories: list[ViewStory] = []
        rows = await self._session.stream(newest)
        try:
            async for row, earlier, verdict in rows:
                story = _story(row, earlier, verdict)
                if story is not None and in_feed(story) and (kept(story) or not kept_only):
                    stories.append(story)
                if len(stories) == limit:
                    break
        finally:
            await rows.close()
        return FeedPage.of(stories)


def _verdict(row: VerdictRow | None) -> Verdict | None:
    """``None`` for no verdict, a ``gone`` one, or one that no longer passes its checks (the story is then read as not
    judged yet, never dropped)."""
    if row is None or row.outcome not in ("kept", "dropped"):
        return None
    return rechecked(
        f"verdict {row.story_id}",
        lambda: Verdict.model_validate(
            {
                "outcome": row.outcome,
                "story_version": row.story_version,
                "profile_version": row.profile_version,
                "score": row.score,
                "matched": row.matched,
                "reason": row.reason,
                "judged_at": row.judged_at,
            }
        ),
    )


def _story(row: ViewStoryRow, earlier: str | None, verdict: VerdictRow | None = None) -> ViewStory | None:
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
            verdict=_verdict(verdict),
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
