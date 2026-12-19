"""Every event type end to end through its contract: subject, catalog, and the bytes of a reply."""

import json
from datetime import UTC, datetime
from typing import Any, get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.catalog import EVENT_PAYLOADS, RETIRED, payload_model
from contracts.ids import EventId, Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import (
    FetchDue,
    ItemEvidence,
    ItemSeen,
    Member,
    ReadDue,
    ReadmeTarget,
    SourceTitle,
    StoryChanged,
    Tick,
)
from contracts.internal.fetch import GitHubRepo
from contracts.protocol import Envelope, EventPayload, EventType, Handled, OutgoingEvent, RetiredEventType, render_reply
from contracts.published import Lead, Summary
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
        ItemSeen(
            item_id=ITEM,
            read_id=READ,
            link=LINK,
            source_id=SOURCE,
            publisher=PUBLISHER,
            title=UntrustedText("A <b>title</b>"),
            excerpt=UntrustedText("What the feed says"),
            sighted_at=NOW,
        ),
        ITEM,
    ),
    (
        ItemEvidence(
            item_id=ITEM,
            revision=2,
            source_titles=(SourceTitle(source_id=SOURCE, title=UntrustedText("The title a source gives"), since=2),),
            title=UntrustedText("A <b>title</b>"),
            title_since=1,
            text=UntrustedText("line one\nline two é"),
            readable=True,
            image=_link("https://example.com/pictures/a.jpg"),
            refuses=("summary",),
        ),
        ITEM,
    ),
    (
        StoryChanged(
            story_id=STORY,
            version=1,
            headline=_line("A headline"),
            summary=Summary(opening=(_line("What happened"),), key_points=(_line("Why it matters"),)),
            lead=Lead(url=LINK, publisher=PUBLISHER, readable=True, image=_link("https://example.com/pictures/a.jpg")),
            lead_item_id=ITEM,
            members=(
                Member(item_id=ITEM, revision=1, readable=True, source_id=SOURCE, publisher=PUBLISHER, link=LINK),
            ),
            first_seen=NOW,
            last_seen=NOW,
        ),
        str(STORY),
    ),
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


def test_a_received_picture_is_checked_again() -> None:
    evidence = next(payload for payload, _ in EXAMPLES if isinstance(payload, ItemEvidence))
    bad = evidence.model_dump_json().replace("https://example.com/pictures", "http://example.com/pictures")
    with pytest.raises(ValidationError, match="not-https"):
        ItemEvidence.model_validate_json(bad)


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


AT = "2026-01-02T03:04:00Z"
FIRST_RELEASE: tuple[tuple[EventType, dict[str, Any]], ...] = (
    ("news.tick.v1", {"slot": AT}),
    ("news.read.due.v1", {"readId": READ, "sourceId": SOURCE}),
    (
        "news.fetch.due.v1",
        {"itemId": ITEM, "what": {"kind": "readme", "repo": {"owner": "o", "name": "n"}}},
    ),
    (
        "news.item.seen.v1",
        {"itemId": ITEM, "readId": READ, "link": LINK, "sourceId": SOURCE, "publisher": PUBLISHER}
        | {"title": "A title", "sightedAt": AT},
    ),
    (
        "news.item.evidence.v1",
        {"itemId": ITEM, "revision": 1, "sourceTitles": [{"sourceId": SOURCE, "title": "A title", "since": 1}]}
        | {"title": "", "titleSince": 1, "text": "", "readable": False},
    ),
    (
        "news.story.changed.v2",
        {
            "storyId": str(STORY),
            "version": 1,
            "headline": "A headline",
            "summary": {"opening": ["What happened"], "keyPoints": []},
            "lead": {"url": LINK, "publisher": PUBLISHER, "readable": True},
            "leadItemId": ITEM,
            "members": [
                {"itemId": ITEM, "revision": 1, "readable": True}
                | {"sourceId": SOURCE, "publisher": PUBLISHER, "link": LINK}
            ],
            "firstSeen": AT,
            "lastSeen": AT,
        },
    ),
)
"""The least each event said in the first release, as bytes may still say it on a topic. Never edit a row: an event that
no longer decodes is a breaking change, which is a new event type; its row then moves to :data:`RETIRED_FORMS`."""

RETIRED_FORMS: tuple[tuple[RetiredEventType, dict[str, Any]], ...] = (
    (
        "news.story.changed.v1",
        {
            "storyId": str(STORY),
            "version": 1,
            "headline": "A headline",
            "lead": {"url": LINK, "publisher": PUBLISHER, "readable": True},
            "leadItemId": ITEM,
            "members": [
                {"itemId": ITEM, "revision": 1, "readable": True}
                | {"sourceId": SOURCE, "publisher": PUBLISHER, "link": LINK}
            ],
            "firstSeen": AT,
            "lastSeen": AT,
        },
    ),
)
"""The first form of each retired type, as it may still be on a topic: every event route answers it 200 with nothing
done (``events.intake``), and no model decodes it."""

each_old_event = pytest.mark.parametrize(
    ("event_type", "data"), FIRST_RELEASE, ids=[event_type for event_type, _ in FIRST_RELEASE]
)


def test_every_event_type_has_its_first_form_recorded() -> None:
    assert [event_type for event_type, _ in FIRST_RELEASE] == list(get_args(EventType.__value__))


def test_every_retired_type_has_its_first_form_recorded_and_no_model() -> None:
    assert {event_type for event_type, _ in RETIRED_FORMS} == RETIRED
    assert RETIRED.isdisjoint(get_args(EventType.__value__))


def _as_said(told: Any, said: Any) -> Any:
    """``told`` with only what ``said`` says, in every record of it: a field added later, nested ones included, has a
    default of its own (``contracts._wire.WireModel``)."""
    if isinstance(said, dict):
        return {name: _as_said(told[name], each) for name, each in said.items()}
    if isinstance(said, list):
        return [_as_said(was, each) for was, each in zip(told, said, strict=True)]
    return told


@each_old_event
def test_an_older_senders_event_is_understood(event_type: EventType, data: dict[str, Any]) -> None:
    payload = payload_model(event_type).model_validate_json(json.dumps(data))
    assert _as_said(payload.model_dump(mode="json"), data) == data


def _with_more(value: Any) -> Any:
    """``value`` with a field of a later release in every record of it."""
    if isinstance(value, dict):
        return {name: _with_more(each) for name, each in value.items()} | {"addedLater": {"any": ["thing"]}}
    return [_with_more(each) for each in value] if isinstance(value, list) else value


@each_old_event
def test_a_newer_senders_event_is_understood(event_type: EventType, data: dict[str, Any]) -> None:
    model = payload_model(event_type)
    assert model.model_validate_json(json.dumps(_with_more(data))) == model.model_validate_json(json.dumps(data))


def _called(since: int) -> dict[str, Any]:
    return {"sourceId": SOURCE, "title": "A title", "since": since}


@pytest.mark.parametrize(
    "wrong",
    [
        {"revision": 0},
        {"readable": False},
        {"titleSince": 0},
        {"titleSince": 3},
        {"sourceTitles": [_called(0)]},
        {"sourceTitles": [_called(1), _called(3)]},
    ],
    ids=str,
)
def test_evidence_that_cannot_be_is_refused(wrong: dict[str, Any]) -> None:
    fields = {"itemId": ITEM, "revision": 2, "sourceTitles": [_called(2)]}
    fields |= {"title": "", "titleSince": 2, "text": "a text", "readable": True}
    for right in (fields, fields | {"sourceTitles": []}):
        ItemEvidence.model_validate_json(json.dumps(right))
    with pytest.raises(ValidationError):
        ItemEvidence.model_validate_json(json.dumps(fields | wrong))


@pytest.mark.parametrize("name", ["sourcing", "another-reader", "reader2", "a" * 63])
def test_any_well_formed_name_may_send(name: str) -> None:
    tick = Tick(slot=NOW)
    assert (
        Envelope[Tick](id=EVENT, source=name, type=tick.event_type, subject="tick", time=NOW, data=tick).source == name
    )


@pytest.mark.parametrize("name", ["", "A-Reader", "a reader", "-reader", "a\n", "a.reader", "a" * 64])
def test_a_senders_name_is_checked_for_its_form(name: str) -> None:
    tick = Tick(slot=NOW)
    with pytest.raises(ValidationError, match="pattern"):
        Envelope[Tick](id=EVENT, source=name, type=tick.event_type, subject="tick", time=NOW, data=tick)
