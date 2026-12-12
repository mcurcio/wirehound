"""Protocol test (b): an app that dies inside its transaction has done nothing, and the event comes again."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = [
    pytest.mark.timeout(400),
    pytest.mark.xfail(strict=True, run=False, reason="S2.1: Story desk places by the sameness judge"),
]


def test_a_read_whose_app_died_before_commit_is_applied_once(stack: "Stack") -> None:
    with stack.replies_held() as held:
        event_id, read_id = stack.read("protocol-b", "2026-01-01T00:00Z")
        held.until_stopped("protocol-b")
        stack.compose("kill", "sourcing")
    stack.start("sourcing")

    reply = stack.stored_reply(event_id)
    seen = stack.tap.until(3, "items", "news.item.seen.v1", readId=read_id)
    items = {event.data["itemId"] for event in seen}
    assert len(items) == 3
    # The last thing the read leads to: by now a second set of events would be on its topic.
    for item_id in items:
        stack.tap.until(1, "stories", "news.story.changed.v1", leadItemId=item_id)
    assert len(stack.tap.on("items", "news.item.seen.v1", readId=read_id)) == 3
    assert {event.id for event in seen} <= {event["envelope"]["id"] for event in reply["emit"]}
    for item_id in items:
        sightings = "SELECT count(*) FROM sightings WHERE item_id = %s AND read_id = %s"
        assert stack.sourcing_row(sightings, item_id, read_id) == 1
