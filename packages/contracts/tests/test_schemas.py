"""Every event payload's schema is its snapshot: a contract change is reviewed as a diff of data."""

import json

import pytest

from contracts.catalog import EVENT_PAYLOADS
from contracts.protocol import EventPayload
from contracts.schemas import SNAPSHOTS, breaking, rendered, schema_of


@pytest.mark.parametrize("model", EVENT_PAYLOADS, ids=lambda model: model.event_type)
def test_a_payloads_schema_is_its_snapshot(model: type[EventPayload]) -> None:
    snapshot = SNAPSHOTS / f"{model.event_type}.json"
    assert snapshot.exists(), f"no snapshot: python -m contracts.schemas --write ({snapshot.name})"
    current = schema_of(model)
    if snapshot.read_text() == rendered(current):
        return
    broken = breaking(json.loads(snapshot.read_text()), current)
    assert not broken, f"{model.event_type} changed in a way a receiver cannot read; that is a new event type: {broken}"
    pytest.fail(f"{model.event_type} gained fields: write the snapshots again (python -m contracts.schemas --write)")


def test_a_removed_or_newly_required_field_is_breaking_and_a_new_optional_one_is_not() -> None:
    properties: dict[str, object] = {"a": {"type": "string"}, "b": {"type": "integer"}}
    before: dict[str, object] = {"type": "object", "properties": properties, "required": ["a"]}
    added = before | {"properties": properties | {"c": {"type": "string"}}}
    assert breaking(before, added) == []
    assert breaking(before, before | {"properties": {"a": {"type": "string"}}}) == ["$.b: removed"]
    assert breaking(before, before | {"required": ["a", "b"]}) == ["$.b: newly required"]
