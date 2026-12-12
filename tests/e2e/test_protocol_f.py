"""Protocol test (f): an event its app can never handle goes to the dead-letter topic, and its partition moves on."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

import pytest

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle
from primitives.result import Ok

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = [
    pytest.mark.timeout(400),
    pytest.mark.xfail(strict=True, run=False, reason="S2.1: Story desk places by the sameness judge"),
]

NOW: Final = datetime(2026, 1, 1, tzinfo=UTC)

IN_FLIGHT: Final = 8
"""The hop's ``checkpoint_limit``: so many events of a partition run beside a refused one, and no more."""


def _link(address: str) -> CheckedLink:
    checked = check_link(address)
    assert isinstance(checked, Ok)
    return checked.value


def test_an_invalid_payload_is_dead_lettered_and_the_partition_moves_on(stack: "Stack") -> None:
    item_id = ItemId("f" * 64)  # one key, so one partition: each event waits for those before it
    valid = ItemSeen(
        item_id=item_id,
        read_id=ReadId("protocol-f@2026-01-01T00:00Z"),
        link=_link("https://github.com/protocol-f/valid"),
        source_id=SourceId("protocol-f"),
        publisher=Host("github.com"),
        title=UntrustedText("protocol-f/valid: a title"),
        sighted_at=NOW,
    )
    invalid = valid.model_dump(mode="json") | {"link": "http://github.com/protocol-f/invalid"}
    # One more than run at once: if the hop only refused them, the valid one could not be reached.
    refused = {str(stack.emit(valid, data=invalid)) for _ in range(IN_FLIGHT + 1)}
    stack.emit(valid)
    stack.emit(
        ItemEvidence(
            item_id=item_id,
            revision=1,
            source_titles=(SourceTitle(source_id=valid.source_id, title=valid.title, since=1),),
            title=UntrustedText("protocol-f/valid: a title"),
            title_since=1,
            text=UntrustedText("a text"),
            readable=True,
        )
    )

    dead = stack.tap.until(len(refused), "dead-letter", "news.item.seen.v1", itemId=item_id)
    assert {event.id for event in dead} == refused
    for event in dead:
        assert event.data == invalid
        assert event.headers["hop_reason"] == "link: Value error, not a checked link: not-https"
        assert (event.headers["kafka_key"], event.headers["hop_from_topic"]) == (item_id, "items")
    story = stack.tap.until(1, "stories", "news.story.changed.v1", leadItemId=item_id)[0]
    assert story.data["lead"]["url"] == valid.link
