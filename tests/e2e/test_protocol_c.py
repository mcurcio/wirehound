"""Protocol test (c): a broker away for longer than a client's retries costs no event, even when the app's answer was
lost meanwhile and the hop had to ask again."""

from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = [
    pytest.mark.timeout(400),
    pytest.mark.xfail(strict=True, run=False, reason="S2.1: the stack starts Story desk, rebuilt on sameness"),
]

GAVE_UP: Final = "produce partition load error"
"""What the hop's Kafka client logs when one whole round of its retries has failed."""
ROUNDS: Final = 3


def test_a_reply_in_flight_outlives_the_broker(stack: "Stack") -> None:
    with stack.replies_held() as held:
        event_id, read_id = stack.read("protocol-c", "2026-01-01T00:00Z")
        held.until_stopped("protocol-c")
        stack.compose("kill", "kafka")
        # The call gets no answer, so the hop refuses the event while Kafka cannot hand it out again.
        stack.compose("kill", "sourcing")
    stack.start("sourcing")
    reply = stack.stored_reply(event_id)

    def rounds_failed() -> bool:
        log = stack.compose("logs", "--no-log-prefix", "sourcing-hop").splitlines()
        return sum(GAVE_UP in line and "label=events" in line for line in log) >= ROUNDS

    stack.eventually(rounds_failed, "the hop's client failing to write the reply, round after round")
    stack.start("kafka")

    expected = {event["envelope"]["id"] for event in reply["emit"]}
    assert len(expected) == 6
    seen = stack.tap.until(3, "items", "news.item.seen.v1", seconds=120, readId=read_id)
    fetches = {
        event.id
        for item in {event.data["itemId"] for event in seen}
        for event in stack.tap.until(1, "reads", "news.fetch.due.v1", itemId=item)
    }
    assert {event.id for event in seen} | fetches == expected
