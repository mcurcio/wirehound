"""The author's side (scope ``author``): read and write the profile, record and read feedback. A profile write only
adds the version: the next ticks re-judge every story told within ``domain.scoring.REJUDGE_WINDOW``
(``StoryRepository.due``), and no event is owed (D1: the database is the record)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from contracts.ids import ConsumerName
from contracts.published import Feedback, Profile, ProfileDraft, ProfileWritten
from interest_desk.domain.profile import changes, replaces, written
from interest_desk.ports import InterestDeskScope
from persistence.ports import Actor, ConsumerCause, UnitOfWork

PROFILE_SUBJECT: Final = "profile"
"""The one subject every profile write locks, so two writes never interleave."""

MAX_FEEDBACK: Final = 500
"""Feedback one read answers at most."""


@final
@dataclass(frozen=True, slots=True)
class Conflict:
    """Another version is in force than the one the draft names."""

    current: int | None


class Author:
    def __init__(self, units: UnitOfWork[InterestDeskScope]) -> None:
        self._units = units

    async def profile(self, author: ConsumerName) -> Profile | None:
        async def read(scope: InterestDeskScope) -> Profile | None:
            return await scope.profiles.current()

        return await self._units.run(_actor(author), read)

    async def write(self, author: ConsumerName, draft: ProfileDraft, *, dry_run: bool) -> ProfileWritten | Conflict:
        """The version ``draft`` makes and the gated changes it makes; with ``dry_run`` nothing is stored."""

        async def work(scope: InterestDeskScope) -> ProfileWritten | Conflict:
            held = await scope.profiles.current()
            if not replaces(held, draft):
                return Conflict(None if held is None else held.version)
            profile = written(held, draft)
            if not dry_run:
                await scope.profiles.add(profile)
            return ProfileWritten(version=profile.version, changes=changes(held, draft), dry_run=dry_run)

        return await self._units.run(_actor(author), work, subject=PROFILE_SUBJECT)

    async def record(self, author: ConsumerName, feedback: Feedback) -> None:
        async def work(scope: InterestDeskScope) -> None:
            await scope.feedback.add(feedback)

        await self._units.run(_actor(author), work)

    async def feedback(self, author: ConsumerName, since: datetime) -> Sequence[Feedback]:
        async def read(scope: InterestDeskScope) -> Sequence[Feedback]:
            return await scope.feedback.since(since, MAX_FEEDBACK)

        return await self._units.run(_actor(author), read)


def _actor(author: ConsumerName) -> Actor:
    return Actor("interest-desk", ConsumerCause(author))
