"""``StoryChanged``, ``StoryGone`` and ``StoryJudged`` → the view. Replies with no events at M1 (``NewsReport`` is
M3)."""

from consumer_api.ports import ConsumerApiScope
from contracts.internal.events import StoryChanged, StoryGone, StoryJudged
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


class StoryJudgedHandler:
    async def prepare(self, event: Envelope[StoryJudged], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[StoryJudged], prepared: None, scope: ConsumerApiScope) -> Applied | Stale:
        # The latest verdict wins; a story it names may not have arrived yet.
        await scope.view.apply_verdict(event.data)
        return Applied(emit=())
