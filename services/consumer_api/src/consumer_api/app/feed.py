"""The feed query: the view's page, rendered, or "not modified"."""

from dataclasses import dataclass
from typing import final

from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import FEED_LIMIT
from consumer_api.ports import ConsumerApiScope, ETag, FeedRenderer
from persistence.ports import Actor, ConsumerCause, UnitOfWork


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
    def __init__(self, units: UnitOfWork[ConsumerApiScope], renderer: FeedRenderer, *, kept_only: bool = False) -> None:
        """``kept_only``: the feed of the stories the Interest desk kept (``/interest.atom``)."""
        self._units = units
        self._renderer = renderer
        self._kept_only = kept_only

    async def feed(self, consumer: Consumer, if_none_match: str | None) -> FeedDocument | NotModified:
        """Requires scope ``feed`` (else ``PermissionError``). ``if_none_match`` is the header's value as it came."""
        if consumer.scope != "feed":
            raise PermissionError(f"consumer {consumer.name} has no scope feed")
        actor = Actor("consumer-api", ConsumerCause(consumer.name))
        page = await self._units.run(actor, lambda scope: scope.view.feed(FEED_LIMIT, kept_only=self._kept_only))
        etag = page.document_etag(self._renderer)
        if if_none_match is not None and _matches(if_none_match, etag):
            return NotModified(etag)
        return FeedDocument(body=self._renderer.render(page.stories), etag=etag)


def _matches(if_none_match: str, etag: ETag) -> bool:
    """RFC 9110 §13.1.2: ``*``, or a list holding the validator by weak comparison (a proxy that compresses the feed
    marks it ``W/``). Our validators hold no comma, so splitting at commas never joins or breaks one that matches."""
    held = [each.strip().removeprefix("W/") for each in if_none_match.split(",")]
    return held == ["*"] or etag in held
