"""The only builder of ``OutgoingEvent``: topic, type and subject come from the payload, id and time from the clock."""

from contracts.ids import EventId
from contracts.protocol import Envelope, EventPayload, OutgoingEvent, ServiceName
from primitives.clock import Clock


class Emitter:
    def __init__(self, service: ServiceName, clock: Clock) -> None:
        self._service = service
        self._clock = clock

    def emit[C: EventPayload](
        self, payload: EventPayload, *, cause: Envelope[C], replay: bool = False
    ) -> OutgoingEvent:
        """A new envelope: fresh UUIDv7 id, ``source`` this service, ``type``/``topic`` from the payload class,
        ``subject`` from ``payload.subject()``, ``time`` now, ``traceparent`` carried from ``cause``. ``replay`` is
        true only for a page answering ``ReplayRequested``."""
        envelope = Envelope[EventPayload](
            id=EventId(self._clock.new_id()),
            source=self._service,
            type=payload.event_type,
            subject=payload.subject(),
            time=self._clock.now(),
            traceparent=cause.traceparent,
            replay=replay,
            data=payload,
        )
        return OutgoingEvent(topic=payload.event_topic, envelope=envelope)
