"""The daily allowance of digest-model calls: an install caps the state steps (each one digest-model call) a UTC day
takes, so a backlog cannot spend a model a provider limits in one go; verify steps spend the other model and are not
counted. Each call is counted in the desk's records before it is made, in its own short transaction that commits
whatever the call then does: a call that fails or times out still counts, and a restart or a second pod resets
nothing."""

import logging
from datetime import UTC
from typing import Final, final

from digest_desk.ports import DigestDeskScope
from persistence.ports import Actor, UnitOfWork
from primitives.clock import Clock

_LOG: Final = logging.getLogger(__name__)


class DailyAllowance:
    def __init__(self, units: UnitOfWork[DigestDeskScope], clock: Clock, per_day: int) -> None:
        self._units = units
        self._clock = clock
        self._per_day = per_day

    def for_reply(self, actor: Actor) -> "ReplyAllowance":
        """The allowance as one reply spends it, each call counted as done by ``actor``."""
        return ReplyAllowance(self, actor)

    async def take(self, actor: Actor) -> bool:
        """Count one digest-model call for today (UTC) and answer ``True``; ``False``, counting nothing, when the day's
        allowance is spent."""
        day = self._clock.now().astimezone(UTC).date()
        return await self._units.run(actor, lambda scope: scope.allowance.take(day, self._per_day))


@final
class ReplyAllowance:
    """One reply's share: once the day's allowance is found spent, it asks the records no more and logs it once."""

    def __init__(self, allowance: DailyAllowance, actor: Actor) -> None:
        self._allowance = allowance
        self._actor = actor
        self._spent = False

    async def take(self) -> bool:
        """Whether the reply may make one more digest-model call, which is then counted."""
        if not self._spent and not await self._allowance.take(self._actor):
            self._spent = True
            _LOG.info("the day's digest calls are spent")
        return not self._spent
