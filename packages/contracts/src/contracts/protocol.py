"""The protocol between a hop (or any replacement carrier) and an app's event route (interfaces §2).

HTTP request, ``POST /v1/events``: the body is the Kafka value (the payload's JSON); the envelope travels as headers
named in :class:`HopHeader` (CloudEvents binary mode, ``ce_*``), with the Kafka position and the hop's token and
protocol version. The response is a :data:`Reply`; only a 200 reply is ever stored (rule 2).
"""

from typing import Annotated, ClassVar, Final, Literal, NewType, Self, final

from pydantic import SerializeAsAny, StringConstraints, model_validator

from contracts._wire import WireModel
from contracts.ids import EventId, Instant

PROTOCOL_VERSION: Final = "v1"
"""The hop file's version (``pipelines/hop.v1.yaml``); a request carrying another is refused 503 ``hop-version``."""

type ServiceName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
"""Who sent an event, under the sender's own name: checked for its form, never against a list, so that another program
can take a service's place. It says who to ask about an event and decides nothing."""

type LogicalTopic = Literal["ticks", "reads", "fetches", "items", "articles", "digests", "stories", "interest"]
"""Topics an app may emit to. Every topic is a change stream with a stated horizon, sized per topic: each service's
database is the record (``articles``, ``digests`` and ``stories`` are also compacted). ``ticks`` carries the clock to
every service that drains due work; ``fetches`` carries reads of the Reader apart from ``reads``, so a slow page never
holds up a source. Physical names come from the hop's environment (``KAFKA_TOPIC_<NAME>``).
``dead-letter`` is not here: only a hop writes it, never a reply."""

type EventType = Literal[
    "news.tick.v1",
    "news.read.due.v1",
    "news.fetch.due.v1",
    "news.item.seen.v1",
    "news.item.evidence.v1",
    "news.article.rendered.v1",
    "news.article.digest.v1",
    "news.story.changed.v2",
    "news.story.gone.v1",
    "news.story.judged.v1",
]
"""Every event type in use; a breaking change is a new type (rule 8), and a field added later is not one
(:class:`~contracts._wire.WireModel`). ``contracts.catalog`` maps each to its model."""

type RetiredEventType = Literal["news.story.changed.v1"]
"""Types a breaking change replaced. Their events may still be on a topic; nothing sends them and no route decodes them:
every event route answers one 200 with nothing emitted and nothing stored (``events.intake``)."""


class EventPayload(WireModel):
    """Base of every event's ``data``. Each subclass names its type and topic once, and derives its own subject."""

    event_type: ClassVar[EventType]
    event_topic: ClassVar[LogicalTopic]

    def subject(self) -> str:
        """The envelope subject, which is also the Kafka key (interfaces §4 "Key" column)."""
        raise NotImplementedError


class Envelope[D](WireModel):
    """One event as an app sees it. ``D`` is the payload model when decoded, or ``EventPayload`` when emitted."""

    id: EventId
    source: ServiceName
    type: EventType
    subject: str
    time: Instant
    traceparent: str | None = None
    data: SerializeAsAny[D]
    """Always written in full as its own model, also when ``D`` is the ``EventPayload`` base."""

    @model_validator(mode="after")
    def _subject_is_the_payloads_own(self) -> Self:
        """One subject's events are kept in order by this field (rule 3), so a sender may not name another."""
        if isinstance(self.data, EventPayload) and self.subject != self.data.subject():
            raise ValueError("the subject is not the payload's own")
        return self


@final
class OutgoingEvent(WireModel):
    """One event of a reply. The hop writes ``envelope.data`` as the value, keyed by ``envelope.subject``, with the
    envelope's other fields as ``ce_*`` headers, to the physical topic for ``topic``.

    Built only by ``events.emitter.Emitter`` so ``topic``, ``type`` and ``subject`` always agree with the payload.
    """

    topic: LogicalTopic
    envelope: Envelope[EventPayload]


@final
class Handled(WireModel):
    """200: handled, parked as waiting work, or a repeat. ``emit`` may be empty (the hop then only acknowledges)."""

    status: Literal[200] = 200
    emit: tuple[OutgoingEvent, ...]


@final
class Unauthorized(WireModel):
    """401: the hop's token is wrong. Refused; the input comes again (a misconfigured install stops loudly)."""

    status: Literal[401] = 401


@final
class NotNow(WireModel):
    """503: refused, comes again; its partition waits (alerted)."""

    status: Literal[503] = 503
    reason: Literal["unavailable", "unknown-type", "hop-version"]


@final
class Never(WireModel):
    """422: the payload fails its type's schema. The hop writes the event to ``dead-letter`` with ``reason``."""

    status: Literal[422] = 422
    reason: str


type Reply = Handled | Unauthorized | NotNow | Never

RenderedReply = NewType("RenderedReply", bytes)
"""A :class:`Handled` reply as the exact response body bytes; stored once and returned byte for byte on a repeat."""


class HopHeader:
    """HTTP header names on ``POST /v1/events``. The hop file sets the same names; ``bento test`` and the protocol
    tests keep the two in step."""

    AUTHORIZATION: Final = "authorization"
    """``Bearer <HOP_TOKEN>``."""
    PROTOCOL: Final = "x-hop-protocol"
    """Equals :data:`PROTOCOL_VERSION`."""
    TOPIC: Final = "kafka_topic"
    """The physical topic; for logs only."""
    PARTITION: Final = "kafka_partition"
    OFFSET: Final = "kafka_offset"
    """For logs; never an idempotency key."""
    ID: Final = "ce_id"
    SOURCE: Final = "ce_source"
    TYPE: Final = "ce_type"
    SUBJECT: Final = "ce_subject"
    TIME: Final = "ce_time"
    TRACEPARENT: Final = "traceparent"


def render_reply(reply: Handled) -> RenderedReply:
    """Serialise a 200 reply to its response body, payloads in full (:class:`Envelope` ``data``)."""
    return RenderedReply(reply.model_dump_json().encode())
