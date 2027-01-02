"""What ``pipelines/hop.v1.yaml`` rests on, shown on real Bento and Kafka: the trial hop is the published file in front
of an app that answers as told. The file's header states what these prove."""

import json
from itertools import count, pairwise
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)

_NUMBERS: Final = count(1)


def _outgoing(topic: str, subject: str) -> dict[str, object]:
    envelope = {
        "id": str(UUID(int=next(_NUMBERS))),
        "source": "sourcing",
        "type": "news.item.seen.v1",
        "subject": subject,
        "time": "2026-01-01T00:00:00Z",
        "traceparent": None,
        "data": {"case": subject},
    }
    return {"topic": topic, "envelope": envelope}


def _handled(*emit: dict[str, object]) -> tuple[int, object]:
    return 200, {"status": 200, "emit": emit}


def _ask(stack: "Stack", name: str, *answers: tuple[int, object], topic: str = "trial-a") -> dict[str, Any]:
    """An event the app will answer with ``answers`` in turn; all on one partition, in order."""
    data = {"answers": answers}
    stack.send(topic, data, key="one-partition", headers={"ce_id": name, "ce_type": "trial", "ce_subject": name})
    sent: dict[str, Any] = json.loads(json.dumps(data))
    return sent


def _committed(stack: "Stack") -> dict[str, int]:
    """The trial group's committed offset on each topic (every event of one topic is on one partition)."""
    return {topic: at for (topic, _), at in stack.committed("trial").items()}


def test_the_hop_moves_on_only_when_the_whole_reply_is_written(stack: "Stack") -> None:
    _ask(stack, "written", _handled(_outgoing("items", "written-1"), _outgoing("items", "written-2")))
    _ask(stack, "empty", _handled())
    _ask(stack, "refused", (503, {}), (401, {}), (500, {}), _handled(_outgoing("items", "refused")))
    never = _ask(stack, "never", (422, {"status": 422, "reason": "link: not-https"}))
    _ask(stack, "half", _handled(_outgoing("items", "half"), _outgoing("late", "half")))  # `trial-late` is missing
    _ask(stack, "after", _handled(_outgoing("items", "after")))
    _ask(stack, "other-topic", _handled(_outgoing("items", "other-topic")), topic="trial-b")

    # Both topics of the comma-separated list are read; each reply is split and keyed.
    for subject in ("written-1", "written-2", "refused", "half", "after", "other-topic"):
        written = stack.tap.until(1, "trial-out", case=subject)
        assert {event.headers["kafka_key"] for event in written} == {subject}
    dead = stack.tap.until(1, "dead-letter", "trial")
    assert [(event.id, event.data, event.headers["hop_reason"]) for event in dead] == [
        ("never", never, "link: not-https")
    ]
    stack.eventually(lambda: len(stack.calls()["half"]) >= 2, "the half-written reply asked for again")
    # One call per event; a refused one came again until it was handled, and was not skipped.
    calls = stack.calls()
    asked = {name: len(made) for name, made in calls.items() if name != "half"}
    assert asked == {"written": 1, "empty": 1, "refused": 4, "never": 1, "after": 1, "other-topic": 1}
    headers = calls["written"][0]
    assert (headers["x-hop-protocol"], headers["kafka_topic"], headers["kafka_offset"]) == ("v1", "trial-a", "0")

    # A later event's commit carries every position that may move. The half-written reply holds its topic's back at
    # itself, though the event after it is done; everything before it, the empty reply included, is committed.
    _ask(stack, "later", _handled(_outgoing("items", "later")), topic="trial-b")
    stack.eventually(lambda: _committed(stack).get("trial-b") == 2, "the later event committed")
    assert _committed(stack) == {"trial-a": 4, "trial-b": 2}

    stack.create_topic("trial-late")
    stack.eventually(lambda: _committed(stack).get("trial-a") == 6, "the whole reply written, and its event committed")


def test_a_hop_of_one_thread_takes_one_event_at_a_time_in_order(stack: "Stack") -> None:
    """The first event keeps the hop busy while the others queue, so they are fetched together: without ``HOP_THREADS``
    they would be handled together, whatever ``HOP_CHECKPOINT_LIMIT`` is."""
    names = [f"serial-{number}" for number in range(8)]
    for name in names:
        data = {"answers": [_handled()], "seconds": 0.5}
        stack.send("trial-serial", data, key="one", headers={"ce_id": name, "ce_type": "trial", "ce_subject": name})
    stack.eventually(lambda: set(names) <= stack.calls().keys(), "every event handled")
    made = [(float(call["began"]), float(call["ended"])) for name in names for call in stack.calls()[name]]
    assert len(made) == len(names)
    assert all(ended <= began for (_, ended), (began, _) in pairwise(made))
