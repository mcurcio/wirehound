"""The only builder of ``OutgoingEvent``: topic, type and subject come from the payload, id and time from the clock."""

from contracts.ids import EventId
from contracts.protocol import Envelope, EventPayload, OutgoingEvent, ServiceName
from primitives.clock import Clock


class Emitter:
    def __init__(self, service: ServiceName, clock: Clock) -> None:
        self._service = service
        self._clock = clock

    def emit[C: EventPayload](self, payload: EventPayload, *, cause: Envelope[C]) -> OutgoingEvent:
        """A new envelope: fresh UUIDv7 id, ``source`` this service, ``type``/``topic`` from the payload class,
        ``subject`` from ``payload.subject()``, ``time`` now, ``traceparent`` carried from ``cause``."""
        envelope = Envelope[EventPayload](
            id=EventId(self._clock.new_id()),
            source=self._service,
            type=payload.event_type,
            subject=payload.subject(),
            time=self._clock.now(),
            traceparent=cause.traceparent,
            data=payload,
        )
        return OutgoingEvent(topic=payload.event_topic, envelope=envelope)

    def emit_for_command(self, payload: EventPayload) -> OutgoingEvent:
        """:meth:`emit` for an operator command, which no event caused: no ``traceparent``. Never a reply's event: it
        goes to the service's outbox, and the next event that drains it carries it."""
        envelope = Envelope[EventPayload](
            id=EventId(self._clock.new_id()),
            source=self._service,
            type=payload.event_type,
            subject=payload.subject(),
            time=self._clock.now(),
            data=payload,
        )
        return OutgoingEvent(topic=payload.event_topic, envelope=envelope)
