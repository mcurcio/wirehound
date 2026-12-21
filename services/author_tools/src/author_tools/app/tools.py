"""What each tool does, over the two ports. The one rule of its own: ``profile_set`` stores a profile only when the
caller names exactly the gated changes the write makes (IN2, D3), so a tool gate that matches that argument sees what a
person approves."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from author_tools.ports import Conflict, DeskPort, StoriesPort
from contracts.ids import StoryId
from contracts.published import (
    Feedback,
    Profile,
    ProfileChange,
    ProfileDraft,
    ProfileWritten,
    ReportedStory,
    StoriesPage,
)

MAX_LIMIT: Final = 100
"""Stories one ``stories_list`` call answers at most: an agent's context is smaller than a page of 500."""


@final
@dataclass(frozen=True, slots=True)
class ChangesDiffer:
    """``profile_set`` named other changes than the write makes: nothing is stored."""

    named: tuple[ProfileChange, ...]
    made: tuple[ProfileChange, ...]


class AuthorTools:
    def __init__(self, stories: StoriesPort, desk: DeskPort) -> None:
        self._stories = stories
        self._desk = desk

    async def stories_list(self, *, after: str | None, since: datetime | None, kept: bool, limit: int) -> StoriesPage:
        if after is not None and since is not None:
            raise ValueError("after or since, not both")
        if not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit is from 1 to {MAX_LIMIT}")
        return await self._stories.page(after=after, since=since, kept=kept, limit=limit)

    async def story_get(self, story_id: StoryId) -> ReportedStory | None:
        return await self._stories.story(story_id)

    async def profile_get(self) -> Profile | None:
        return await self._desk.profile()

    async def profile_preview(self, draft: ProfileDraft) -> ProfileWritten | Conflict:
        return await self._desk.write(draft, dry_run=True)

    async def profile_set(
        self, draft: ProfileDraft, changes: Sequence[ProfileChange]
    ) -> ProfileWritten | Conflict | ChangesDiffer:
        """A dry run first: the write is made only when ``changes`` are its changes. ``based_on`` fixes the version
        both calls replace, so the second makes the changes the first answered, or is refused 409."""
        preview = await self._desk.write(draft, dry_run=True)
        if isinstance(preview, Conflict):
            return preview
        if sorted(set(changes)) != sorted(preview.changes) or len(set(changes)) != len(changes):
            return ChangesDiffer(named=tuple(changes), made=preview.changes)
        return await self._desk.write(draft, dry_run=False)

    async def feedback_record(self, feedback: Feedback) -> None:
        await self._desk.record(feedback)

    async def feedback_list(self, since: datetime) -> tuple[Feedback, ...]:
        return await self._desk.feedback(since)
