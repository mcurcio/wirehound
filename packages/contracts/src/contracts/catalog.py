"""The event vocabulary's one table: every ``EventType`` and the model that decodes it."""

from typing import Final

from contracts.internal.events import FetchDue, ItemEvidence, ItemSeen, ReadDue, ReplayRequested, StoryChanged, Tick
from contracts.protocol import EventPayload, EventType

EVENT_PAYLOADS: Final[tuple[type[EventPayload], ...]] = (
    Tick,
    ReadDue,
    FetchDue,
    ItemSeen,
    ItemEvidence,
    StoryChanged,
    ReplayRequested,
)
"""Exactly one model per ``EventType`` member (a totality test holds it)."""

_MODEL_OF: Final[dict[EventType, type[EventPayload]]] = {model.event_type: model for model in EVENT_PAYLOADS}


def payload_model(event_type: EventType) -> type[EventPayload]:
    """The model for ``event_type``, from :data:`EVENT_PAYLOADS`."""
    return _MODEL_OF[event_type]
