"""``StoryChanged`` and ``StoryGone`` → the view. Replies with no events at M1 (``NewsReport`` is M3)."""

from consumer_api.ports import ConsumerApiScope
from contracts.internal.events import StoryChanged, StoryGone
from contracts.protocol import Envelope
from events.handler import Applied, Stale


class StoryChangedHandler:
    async def prepare(self, event: Envelope[StoryChanged], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[StoryChanged], prepared: None, scope: ConsumerApiScope) -> Applied | Stale:
        # An older revision changes nothing, and is handled all the same.
        await scope.view.apply_story(event.data)
        return Applied(emit=())


class StoryGoneHandler:
    async def prepare(self, event: Envelope[StoryGone], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[StoryGone], prepared: None, scope: ConsumerApiScope) -> Applied | Stale:
        # A story merged into another leaves the feed; the survivor's own record brings its members.
        await scope.view.apply_gone(event.data)
        return Applied(emit=())
