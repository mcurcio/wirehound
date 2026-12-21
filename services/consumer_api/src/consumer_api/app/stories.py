"""The delivery query (scope ``deliver``): the stories told after a place, a page at a time."""

import base64
import binascii
from datetime import UTC, datetime
from typing import Final, final
from uuid import UUID

from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import reported
from consumer_api.ports import ConsumerApiScope, Told
from contracts.ids import StoryId
from contracts.published import ReportedStory, StoriesPage
from persistence.ports import Actor, ConsumerCause, UnitOfWork

MAX_PAGE: Final = 500
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_NIL: Final = StoryId(UUID(int=0))


class BadCursor(ValueError):
    """A cursor this service did not give out."""


def since(instant: datetime | None) -> Told:
    """The place just before every story told at ``instant`` or later; ``None``: before every story."""
    return Told(_EPOCH if instant is None else instant, _NIL)


def cursor_of(place: Told) -> str:
    """Opaque to a consumer: it only hands it back."""
    raw = f"{place.told_at.astimezone(UTC).isoformat()}|{place.story_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def place_of(cursor: str) -> Told:
    """``BadCursor`` for anything :func:`cursor_of` did not make."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        told_at, story_id = raw.split("|")
        place = Told(datetime.fromisoformat(told_at), StoryId(UUID(story_id)))
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise BadCursor("not a cursor of this service") from error
    if place.told_at.tzinfo is None:
        raise BadCursor("not a cursor of this service")
    return place


@final
class StoriesQuery:
    def __init__(self, units: UnitOfWork[ConsumerApiScope]) -> None:
        self._units = units

    async def one(self, consumer: Consumer, story_id: StoryId) -> ReportedStory | None:
        """Requires scope ``deliver`` (else ``PermissionError``): one story as ``page`` reports it, or ``None``."""
        if consumer.scope != "deliver":
            raise PermissionError(f"consumer {consumer.name} has no scope deliver")
        actor = Actor("consumer-api", ConsumerCause(consumer.name))
        story = await self._units.run(actor, lambda scope: scope.view.story(story_id))
        return None if story is None else reported(story)

    async def page(self, consumer: Consumer, after: Told, limit: int, *, kept_only: bool = False) -> StoriesPage:
        """Requires scope ``deliver`` (else ``PermissionError``); ``ValueError`` for a ``limit`` out of bounds.
        ``kept_only``: only the stories the Interest desk kept; ``more`` and ``next`` then count those."""
        if consumer.scope != "deliver":
            raise PermissionError(f"consumer {consumer.name} has no scope deliver")
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit is from 1 to {MAX_PAGE}")
        actor = Actor("consumer-api", ConsumerCause(consumer.name))
        stories = await self._units.run(actor, lambda scope: scope.view.told_after(after, limit, kept_only=kept_only))
        place = Told(stories[-1].told_at, stories[-1].story_id) if stories else after
        return StoriesPage(
            stories=tuple(reported(story) for story in stories), next=cursor_of(place), more=len(stories) == limit
        )
