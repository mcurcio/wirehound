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


def payload_model(event_type: EventType) -> type[EventPayload]:
    """The model for ``event_type``, from :data:`EVENT_PAYLOADS`."""
    raise NotImplementedError
