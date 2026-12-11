"""The production clock: the only module that reads the system time or mints ids.

Apart from :mod:`primitives.clock` because it imports ``uuid6``: pure modules import the port and reach no library
(import-linter ``pure-no-io``).
"""

from datetime import UTC, datetime
from uuid import UUID

import uuid6  # noqa: TID251 - the one clock


class SystemClock:
    """The system's UTC time and UUIDv7 from ``uuid6``."""

    def now(self) -> datetime:
        return datetime.now(UTC)  # noqa: TID251 - the one clock

    def new_id(self) -> UUID:
        return uuid6.uuid7()
