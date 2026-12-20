"""Protocol test (a): a hop that dies after its app committed loses nothing, resumed work included."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)


def test_a_reply_committed_but_never_written_comes_again_with_its_resumed_work(stack: "Stack") -> None:
    page = "/protocol-a-quillfern-labs/tidepool-sync"
    stack.open_list("protocol-a")
    stack.fail_page(page, times=1)
    _, first = stack.read("protocol-a", "2026-01-01T00:00Z")
    item_id = stack.tap.until(1, "items", "news.item.seen.v1", readId=first)[0].data["itemId"]
    stack.eventually(
        lambda: stack.sourcing_row("SELECT reason FROM waiting_work WHERE subject = %s", item_id), "the README parked"
    )

    with stack.replies_held() as held:
        event_id, second = stack.read("protocol-a", "2026-01-02T00:00Z")
        held.until_stopped("protocol-a")
        # The read and its reply are one commit: neither is there without the other.
        assert stack.sourcing_row("SELECT read_id FROM reads WHERE read_id = %s", second) is None
        stack.compose("pause", "sourcing-hop")
        held.let_go()
        reply = stack.stored_reply(event_id)
        stack.compose("kill", "sourcing-hop")

    assert [event["envelope"]["type"] for event in reply["emit"]] == ["news.item.seen.v1", "news.fetch.due.v1"]
    ids = {event["envelope"]["id"] for event in reply["emit"]}
    assert stack.tap.on("items", readId=second) == []
    repeated = 'events_handled_total{outcome="repeated",type="news.read.due.v1"}'
    before = stack.metric("sourcing", repeated)

    stack.start("sourcing-hop")  # waits out the dead hop's place in the group

    # The README, where the first fetch had nothing but the source's title to tell.
    stack.tap.until(1, "items", "news.item.evidence.v1", seconds=120, itemId=item_id, readable=True)
    story = stack.tap.until(1, "stories", "news.story.changed.v2", leadItemId=item_id)[0]
    assert story.data["lead"]["url"] == f"https://github.com{page}"
    assert stack.metric("sourcing", repeated) > before
    written = [*stack.tap.on("items", readId=second), *stack.tap.on("fetches", "news.fetch.due.v1", itemId=item_id)]
    assert ids <= {event.id for event in written}
    assert {event.id for event in stack.tap.on("items", readId=second)} <= ids
