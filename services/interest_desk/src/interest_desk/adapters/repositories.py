"""SQLAlchemy repositories and the transaction scope for the Interest desk."""

from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import Host, StoryId
from contracts.published import Feedback, Profile
from interest_desk.adapters.tables import SHARED, FeedbackRow, ProfileRow, StoryRow
from interest_desk.domain.story import MAX_ATTEMPTS, HeldStory, LastVerdict
from persistence.ports import StoredReplies
from persistence.sqlalchemy.repositories import SqlStoredReplies
from persistence.sqlalchemy.stored import rechecked

_TOLD: Final = "told"


class SqlProfiles:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def current(self) -> Profile | None:
        """The highest version; ``None`` before the first, or when a stricter check now refuses it (logged and
        counted by ``rechecked``: its next write then fails on the version's key, and the operator sees why)."""
        query = select(ProfileRow).order_by(ProfileRow.version.desc()).limit(1)
        row = (await self._session.execute(query)).scalar_one_or_none()
        if row is None:
            return None
        return rechecked(f"profile {row.version}", lambda: Profile.model_validate(row.body))

    async def add(self, profile: Profile) -> None:
        self._session.add(ProfileRow(version=profile.version, body=profile.model_dump(mode="json")))
        await self._session.flush()


class SqlFeedback:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, feedback: Feedback) -> None:
        self._session.add(
            FeedbackRow(
                story_id=feedback.story_id,
                story_version=feedback.story_version,
                reaction=feedback.reaction,
                said_via=feedback.said_via,
                said_at=feedback.said_at,
            )
        )
        await self._session.flush()

    async def since(self, said_at: datetime, limit: int) -> Sequence[Feedback]:
        query = (
            select(FeedbackRow)
            .where(FeedbackRow.said_at >= said_at)
            .order_by(FeedbackRow.said_at, FeedbackRow.id)
            .limit(limit)
        )
        rows = (await self._session.execute(query)).scalars()
        return tuple(
            Feedback(
                story_id=StoryId(row.story_id),
                story_version=row.story_version,
                reaction=row.reaction,
                said_via=row.said_via,
                said_at=row.said_at,
            )
            for row in rows
        )


class SqlStories:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, story_id: StoryId) -> HeldStory | None:
        row = await self._session.get(StoryRow, story_id, populate_existing=True)
        return None if row is None else _held(row)

    async def save(self, story: HeldStory) -> None:
        row = await self._session.get(StoryRow, story.story_id)
        if row is None:
            row = StoryRow(story_id=story.story_id)
            self._session.add(row)
        row.revision = story.revision
        row.version = story.version
        row.told_at = story.told_at
        row.headline = story.headline
        row.opening = list(story.opening)
        row.publisher = story.publisher
        row.state = story.state
        verdict = story.verdict
        row.verdict_seq = None if verdict is None else verdict.seq
        row.verdict_story_version = None if verdict is None else verdict.story_version
        row.verdict_profile_version = None if verdict is None else verdict.profile_version
        row.due = story.due
        row.attempts = story.attempts
        await self._session.flush()

    async def due(self, limit: int, *, profile_version: int, told_since: datetime) -> Sequence[HeldStory]:
        other_profile = and_(
            StoryRow.told_at >= told_since,
            StoryRow.attempts < MAX_ATTEMPTS,
            or_(StoryRow.verdict_profile_version.is_(None), StoryRow.verdict_profile_version != profile_version),
        )
        query = (
            select(StoryRow)
            .where(StoryRow.state == _TOLD, or_(StoryRow.due, other_profile))
            .order_by(StoryRow.told_at.desc())
            .limit(limit)
        )
        return tuple(_held(row) for row in (await self._session.execute(query)).scalars())


def _held(row: StoryRow) -> HeldStory:
    verdict = (
        None
        if row.verdict_seq is None or row.verdict_story_version is None or row.verdict_profile_version is None
        else LastVerdict(row.verdict_seq, row.verdict_story_version, row.verdict_profile_version)
    )
    return HeldStory(
        story_id=StoryId(row.story_id),
        revision=row.revision,
        version=row.version,
        told_at=row.told_at,
        headline=row.headline,
        opening=tuple(row.opening),
        publisher=Host(row.publisher),
        state="gone" if row.state == "gone" else "told",
        verdict=verdict,
        due=row.due,
        attempts=row.attempts,
    )


class SqlInterestDeskScope:
    def __init__(self, session: AsyncSession) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._profiles = SqlProfiles(session)
        self._feedback = SqlFeedback(session)
        self._stories = SqlStories(session)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def profiles(self) -> SqlProfiles:
        return self._profiles

    @property
    def feedback(self) -> SqlFeedback:
        return self._feedback

    @property
    def stories(self) -> SqlStories:
        return self._stories
