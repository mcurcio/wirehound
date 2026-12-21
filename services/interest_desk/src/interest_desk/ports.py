"""Interest desk's ports: its records (the source of truth, D1): the profile's versions, the feedback, and each story
as held with the verdict it last got."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from contracts.ids import StoryId
from contracts.published import Feedback, Profile
from interest_desk.domain.story import HeldStory
from persistence.ports import TransactionScope


class ProfileRepository(Protocol):
    async def current(self) -> Profile | None:
        """The highest version, or ``None`` before the first."""
        ...

    async def add(self, profile: Profile) -> None:
        """Keep a new version; every earlier one is kept too."""
        ...


class FeedbackRepository(Protocol):
    async def add(self, feedback: Feedback) -> None: ...

    async def since(self, said_at: datetime, limit: int) -> Sequence[Feedback]:
        """Said at or after ``said_at``, the earliest first, at most ``limit``."""
        ...


class StoryRepository(Protocol):
    async def get(self, story_id: StoryId) -> HeldStory | None: ...

    async def save(self, story: HeldStory) -> None:
        """Add or replace."""
        ...

    async def due(self, limit: int, *, profile_version: int, told_since: datetime) -> Sequence[HeldStory]:
        """Told stories (not gone) due a judgement, the most recently told first, at most ``limit``: each marked
        ``due`` (a judgement that could not finish), and each told at or after ``told_since`` whose last verdict is
        on another profile version than ``profile_version``, or that has none, unless it failed
        ``domain.story.MAX_ATTEMPTS`` times. So a profile write only adds the version: the ticks find what it makes
        due, and a tick that judged under the version before is never mistaken for one that judged under it."""
        ...


class InterestDeskScope(TransactionScope, Protocol):
    @property
    def profiles(self) -> ProfileRepository: ...

    @property
    def feedback(self) -> FeedbackRepository: ...

    @property
    def stories(self) -> StoryRepository: ...
