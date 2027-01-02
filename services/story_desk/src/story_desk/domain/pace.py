"""How often an old item gets a turn beside the news: after a pause or an outage the backlog neither spends what the
day's news needs nor fills the day with old stories."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, final

_MINUTE: Final = 60


@final
@dataclass(frozen=True, slots=True)
class Pace:
    old_after: timedelta
    """An item first seen longer ago than this is old; before that it is news."""
    old_every: int
    """Old items have a turn every this many minutes; 1: every minute."""

    def __post_init__(self) -> None:
        if self.old_every < 1:
            raise ValueError("old items need a turn every so many minutes, 1 at least")

    def news_only_since(self, minute: datetime) -> datetime | None:
        """For the minute a tick was sent for: only items first seen since then may be placed. ``None``: old items have
        their turn, so any may. Told by the minute alone, so nothing is kept and a tick sent again answers the same."""
        if int(minute.timestamp()) // _MINUTE % self.old_every == 0:
            return None
        return minute - self.old_after
