"""Author tools' ports: Consumer API's stories (scope ``deliver``) and the Interest desk's author API (scope
``author``). The service holds no records of its own."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, final

from contracts.ids import StoryId
from contracts.published import Feedback, Profile, ProfileDraft, ProfileWritten, ReportedStory, StoriesPage


@final
@dataclass(frozen=True, slots=True)
class Conflict:
    """The desk holds another profile version than the one a draft names."""

    current: int | None


class StoriesPort(Protocol):
    async def page(self, *, after: str | None, since: datetime | None, kept: bool, limit: int) -> StoriesPage:
        """``GET /v1/stories``. Raises ``ValueError`` for a cursor the API refuses, ``Unavailable`` otherwise."""
        ...

    async def story(self, story_id: StoryId) -> ReportedStory | None:
        """``GET /v1/stories/{id}``; ``None`` for 404."""
        ...


class DeskPort(Protocol):
    async def profile(self) -> Profile | None:
        """``GET /v1/profile``; ``None`` before the first."""
        ...

    async def write(self, draft: ProfileDraft, *, dry_run: bool) -> ProfileWritten | Conflict:
        """``PUT /v1/profile``."""
        ...

    async def record(self, feedback: Feedback) -> None:
        """``POST /v1/feedback``."""
        ...

    async def feedback(self, since: datetime) -> tuple[Feedback, ...]:
        """``GET /v1/feedback?since=``."""
        ...
