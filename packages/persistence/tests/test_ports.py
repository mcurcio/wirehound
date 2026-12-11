"""The actor's label and the bound on waiting work."""

from uuid import UUID

import pytest

from contracts.ids import ConsumerName, EventId
from persistence.ports import Actor, Cause, CommandCause, ConsumerCause, EventCause


@pytest.mark.parametrize(
    ("cause", "label"),
    [
        (EventCause(EventId(UUID(int=7))), "consumer-api/event:00000000-0000-0000-0000-000000000007"),
        (ConsumerCause(ConsumerName("a-reader")), "consumer-api/consumer:a-reader"),
        (CommandCause("migrate"), "consumer-api/command:migrate"),
    ],
    ids=["event", "consumer", "command"],
)
def test_an_actor_names_its_service_and_cause(cause: Cause, label: str) -> None:
    assert Actor("consumer-api", cause).label() == label
