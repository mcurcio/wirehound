"""The feed query: the view's page, rendered, or "not modified"."""

from dataclasses import dataclass
from typing import final

from consumer_api.domain.consumers import Consumer
from consumer_api.ports import ConsumerApiScope, ETag, FeedRenderer
from persistence.ports import UnitOfWork


@final
@dataclass(frozen=True, slots=True)
class FeedDocument:
    body: bytes
    etag: ETag


@final
@dataclass(frozen=True, slots=True)
class NotModified:
    etag: ETag


class FeedQuery:
    def __init__(self, units: UnitOfWork[ConsumerApiScope], renderer: FeedRenderer) -> None:
        raise NotImplementedError

    async def feed(self, consumer: Consumer, if_none_match: ETag | None) -> FeedDocument | NotModified:
        """Requires scope ``feed`` (else ``PermissionError``); sets the "feed last fetched" gauge (liveness)."""
        raise NotImplementedError
