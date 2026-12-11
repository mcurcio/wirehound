"""The two failures that cross every layer: something we run is down, and a file the operator wrote cannot be used.

Domain refusals are neither: they are :class:`primitives.result.Err` values, parked as waiting work with a 200 reply.
"""


class Unavailable(Exception):
    """A dependency we run (database, Fetcher) cannot be reached now: the one "not now" signal.

    Raised by adapters; the event route answers it with 503 ``unavailable`` and the hop refuses the input, so Kafka
    delivers the whole event again."""

    def __init__(self, dependency: str) -> None:
        """``dependency`` names what was down (``"database"``, ``"fetcher"``) for the log and the metric label."""
        super().__init__(f"{dependency} is unavailable")
        self.dependency = dependency


class UnusableFile(Exception):
    """A file the operator gave cannot be used, so the start stops. The command line prints the message and nothing
    else: it says where and what is wrong, and never shows a value that may be a secret."""
