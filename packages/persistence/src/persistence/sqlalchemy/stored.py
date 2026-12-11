"""What becomes of a stored value that no longer passes its check: one policy for every repository."""

import logging
from collections.abc import Callable
from typing import Final

from prometheus_client import Counter
from pydantic import ValidationError

_LOG: Final = logging.getLogger(__name__)

_REFUSED: Final = Counter(
    "stored_values_refused", "Times a stored record was left out because a value in it no longer passes its check"
)


def rechecked[T](record: str, read: Callable[[], T]) -> T | None:
    """``read()``, which checks a record's values again as it builds it; ``None`` when one is refused.

    A release can make a check stricter than it was when the value was stored. That record is then left out, logged by
    name and counted, and everything else goes on: raising would refuse the event that met it for ever, and with it
    every event behind it. ``record`` names the record and never holds the value."""
    try:
        return read()
    except ValidationError:
        _REFUSED.inc()
        _LOG.warning("%s left out: a stored value no longer passes its check", record)
        return None
