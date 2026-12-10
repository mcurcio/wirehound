"""Every field of an outgoing event comes from the payload, the cause or the clock."""

from datetime import UTC, datetime
from uuid import UUID

from contracts.ids import EventId, ReadId, SourceId
from contracts.internal.events import ReadDue, Tick
from contracts.protocol import Envelope
from events.emitter import Emitter
from persistence.testing.memory import ManualClock

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)


def test_an_event_is_built_from_its_payload_cause_and_clock() -> None:
    cause = Envelope[Tick](
        id=EventId(UUID(int=1)),
        source="clock",
        type="news.tick.v1",
        subject="tick",
        time=NOW,
        traceparent="00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
        replay=True,
        data=Tick(slot=NOW),
    )
    due = ReadDue(read_id=ReadId("a-source@2026-01-02T03:04Z"), source_id=SourceId("a-source"))
    emitter = Emitter("sourcing", ManualClock(NOW))

    first, second = emitter.emit(due, cause=cause), emitter.emit(due, cause=cause, replay=True)

    assert first.topic == "reads"
    envelope = first.envelope
    assert (envelope.source, envelope.type, envelope.subject) == ("sourcing", "news.read.due.v1", "a-source")
    assert (envelope.time, envelope.traceparent, envelope.data) == (NOW, cause.traceparent, due)
    assert envelope.id.version == 7
    assert (first.envelope.replay, second.envelope.replay) == (False, True)
    assert first.envelope.id != second.envelope.id != cause.id
