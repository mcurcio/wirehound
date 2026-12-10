"""Every event type end to end through its contract: subject, catalog, and the bytes of a reply."""

import json
from datetime import UTC, datetime
from typing import get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.catalog import EVENT_PAYLOADS, payload_model
from contracts.ids import EventId, Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import (
    FetchDue,
    ItemEvidence,
    ItemSeen,
    Member,
    ReadDue,
    ReadmeTarget,
    ReplayRequested,
    StoryChanged,
    Tick,
)
from contracts.internal.fetch import GitHubRepo
from contracts.protocol import Envelope, EventPayload, EventType, Handled, OutgoingEvent, render_reply
from contracts.published import Lead
from primitives.result import Ok

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
ITEM = ItemId("ab" * 32)
SOURCE = SourceId("a-source")
READ = ReadId("a-source@2026-01-02T03:04Z")
STORY = StoryId(UUID("01890000-0000-7000-8000-000000000001"))
EVENT = EventId(UUID("01890000-0000-7000-8000-000000000002"))
PUBLISHER = Host("example.com")


def _line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


def _link(text: str) -> CheckedLink:
    checked = check_link(text)
    assert isinstance(checked, Ok)
    return checked.value


LINK = _link("https://example.com/a")

EXAMPLES: tuple[tuple[EventPayload, str], ...] = (
    (Tick(slot=NOW), "tick"),
    (ReadDue(read_id=READ, source_id=SOURCE), SOURCE),
    (FetchDue(item_id=ITEM, what=ReadmeTarget(repo=GitHubRepo(owner="o", name="n"))), ITEM),
    (
        ItemSeen(item_id=ITEM, read_id=READ, link=LINK, source_id=SOURCE, publisher=PUBLISHER, sighted_at=NOW),
        ITEM,
    ),
    (
        ItemEvidence(
            item_id=ITEM,
            revision=1,
            title=UntrustedText("A <b>title</b>"),
            text=UntrustedText("line one\nline two é"),
            readable=True,
            fetched_at=NOW,
        ),
        ITEM,
    ),
    (
        StoryChanged(
            story_id=STORY,
            version=1,
            headline=_line("A headline"),
            lead=Lead(url=LINK, publisher=PUBLISHER, readable=True),
            lead_item_id=ITEM,
            members=(Member(item_id=ITEM, source_id=SOURCE, publisher=PUBLISHER),),
            first_seen=NOW,
            last_seen=NOW,
        ),
        str(STORY),
    ),
    (ReplayRequested(topic="stories", requester="consumer-api", reason="empty-copy"), "stories"),
)

each_example = pytest.mark.parametrize(
    ("payload", "subject"), EXAMPLES, ids=[payload.event_type for payload, _ in EXAMPLES]
)


def _outgoing(payload: EventPayload) -> OutgoingEvent:
    envelope = Envelope[EventPayload](
        id=EVENT, source="sourcing", type=payload.event_type, subject=payload.subject(), time=NOW, data=payload
    )
    return OutgoingEvent(topic=payload.event_topic, envelope=envelope)


def test_every_event_type_has_a_payload_and_an_example() -> None:
    types = get_args(EventType.__value__)
    assert len(EVENT_PAYLOADS) == len(types)
    for event_type in types:
        assert payload_model(event_type).event_type == event_type
    assert [type(payload) for payload, _ in EXAMPLES] == list(EVENT_PAYLOADS)


@each_example
def test_subject_is_the_key(payload: EventPayload, subject: str) -> None:
    assert payload.subject() == subject


@each_example
def test_a_rendered_reply_carries_the_payload_in_full(payload: EventPayload, subject: str) -> None:
    body = json.loads(render_reply(Handled(emit=(_outgoing(payload),))))
    assert body["status"] == 200
    (event,) = body["emit"]
    assert event["topic"] == payload.event_topic
    assert event["envelope"]["subject"] == subject
    assert event["envelope"]["type"] == payload.event_type
    model = payload_model(event["envelope"]["type"])
    data = json.dumps(event["envelope"]["data"])
    assert data == json.dumps(json.loads(payload.model_dump_json()))
    assert model.model_validate_json(data) == payload


def test_untrusted_text_travels_as_a_plain_string() -> None:
    evidence = next(payload for payload, _ in EXAMPLES if isinstance(payload, ItemEvidence))
    (event,) = json.loads(render_reply(Handled(emit=(_outgoing(evidence),))))["emit"]
    assert event["envelope"]["data"]["title"] == "A <b>title</b>"


def test_rendering_is_repeatable_and_an_empty_reply_is_whole() -> None:
    reply = Handled(emit=tuple(_outgoing(payload) for payload, _ in EXAMPLES))
    assert render_reply(reply) == render_reply(reply)
    assert render_reply(Handled(emit=())) == b'{"status":200,"emit":[]}'


def test_a_received_payload_is_checked_again() -> None:
    seen = next(payload for payload, _ in EXAMPLES if isinstance(payload, ItemSeen))
    bad = seen.model_dump_json().replace("https://", "http://")
    with pytest.raises(ValidationError, match="not-https"):
        ItemSeen.model_validate_json(bad)


@each_example
def test_an_envelope_under_another_subject_is_refused(payload: EventPayload, subject: str) -> None:
    fields = {"id": EVENT, "source": "sourcing", "type": payload.event_type, "time": NOW, "data": payload}
    model = Envelope[EventPayload]
    assert model.model_validate(fields | {"subject": subject}).subject == subject
    with pytest.raises(ValidationError, match="not the payload's own"):
        model.model_validate(fields | {"subject": f"not-{subject}"})
