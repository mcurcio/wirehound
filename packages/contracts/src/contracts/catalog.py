"""The event vocabulary's one table: every ``EventType`` and the model that decodes it, and the retired types."""

from typing import Final, get_args

from contracts.internal.events import (
    ArticleDigest,
    ArticleRendered,
    FetchDue,
    ItemEvidence,
    ItemSeen,
    ReadDue,
    StoryChanged,
    StoryGone,
    StoryJudged,
    Tick,
)
from contracts.protocol import EventPayload, EventType, RetiredEventType

EVENT_PAYLOADS: Final[tuple[type[EventPayload], ...]] = (
    Tick,
    ReadDue,
    FetchDue,
    ItemSeen,
    ItemEvidence,
    ArticleRendered,
    ArticleDigest,
    StoryChanged,
    StoryGone,
    StoryJudged,
)
"""Exactly one model per ``EventType`` member (a totality test holds it)."""

_MODEL_OF: Final[dict[EventType, type[EventPayload]]] = {model.event_type: model for model in EVENT_PAYLOADS}


def payload_model(event_type: EventType) -> type[EventPayload]:
    """The model for ``event_type``, from :data:`EVENT_PAYLOADS`."""
    return _MODEL_OF[event_type]


RETIRED: Final[frozenset[RetiredEventType]] = frozenset(get_args(RetiredEventType.__value__))
"""Every ``RetiredEventType``: none has a model."""
