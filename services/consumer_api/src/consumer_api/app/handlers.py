"""``StoryChanged`` → the view. Replies with no events at M1 (``NewsReport`` is M3)."""

from consumer_api.ports import ConsumerApiScope
from contracts.internal.events import StoryChanged
from contracts.protocol import Envelope
from events.handler import Applied, Stale


class StoryChangedHandler:
    async def prepare(self, event: Envelope[StoryChanged], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[StoryChanged], prepared: None, scope: ConsumerApiScope) -> Applied | Stale:
        await scope.view.apply_story(event.data)  # an older version changes nothing, and is handled all the same
        return Applied(emit=())
