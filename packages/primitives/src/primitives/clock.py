"""The one way any code learns the time or mints an id, so tests can fix both.

Domain code never asks for the time: an app handler reads it from its injected :class:`Clock` and passes it in.
Calling ``datetime.now`` or ``uuid`` constructors anywhere else is a lint failure (ruff TID251).
"""

from datetime import datetime
from typing import Protocol
from uuid import UUID


class Clock(Protocol):
    """Time and fresh ids for one process."""

    def now(self) -> datetime:
        """The current instant, timezone-aware (UTC)."""
        ...

    def new_id(self) -> UUID:
        """A fresh UUIDv7 (time-ordered)."""
        ...


class SystemClock:
    """The production clock: the system's UTC time and UUIDv7 from ``uuid6``."""

    def now(self) -> datetime:
        raise NotImplementedError

    def new_id(self) -> UUID:
        raise NotImplementedError
