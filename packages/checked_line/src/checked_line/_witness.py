"""The capability to construct checked values. Only ``checked_line.line`` and ``checked_line.link`` import it.

Import-linter contract ``witness-private`` forbids every other module from importing this one, and the checked types'
constructors require an instance, so outside code cannot express ``CheckedLine("...")`` (mypy: missing argument).
"""

from typing import final


@final
class Witness:
    """Proof that a value passed its check. Never stored, never exported."""

    __slots__ = ()
