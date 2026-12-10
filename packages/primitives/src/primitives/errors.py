"""The one "not now" signal: an infrastructure dependency is down, so the whole event must come again.

Raised by adapters (the database, the Fetcher client); the event route answers it with 503 ``unavailable`` and the
hop refuses the input, so Kafka delivers it again. Domain refusals are never this: they are
:class:`primitives.result.Err` values, parked as waiting work with a 200 reply.
"""


class Unavailable(Exception):
    """A dependency we run (database, Fetcher) cannot be reached now; the event is retried by redelivery."""

    def __init__(self, dependency: str) -> None:
        """``dependency`` names what was down (``"database"``, ``"fetcher"``) for the log and the metric label."""
        super().__init__(f"{dependency} is unavailable")
        self.dependency = dependency
