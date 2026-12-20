"""JSON Schema snapshots of every event payload, so that a contract change is seen in review as a diff of data.

``python -m contracts.schemas --write`` writes ``packages/contracts/schemas/<event type>.json``; the contracts tests
fail when a payload's schema differs from its snapshot, and say whether the change is additive (a new optional field:
write the snapshots again) or breaking (a removed or newly required field, or a changed type: a new event type)."""

import json
import sys
from pathlib import Path
from typing import Any, Final

from contracts.catalog import EVENT_PAYLOADS

SNAPSHOTS: Final = Path(__file__).resolve().parents[2] / "schemas"


def schema_of(model: type[Any]) -> dict[str, Any]:
    schema: dict[str, Any] = model.model_json_schema(by_alias=True)
    return schema


def rendered(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def breaking(before: Any, after: Any, path: str = "$") -> list[str]:
    """What ``after`` changed in ``before`` that a receiver of ``before`` could not read: a property gone, a property
    newly required, or a different type. Added optional properties and added ``$defs`` are not."""
    found: list[str] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for name, was in before.get("properties", {}).items():
            if name not in after.get("properties", {}):
                found.append(f"{path}.{name}: removed")
            else:
                found += breaking(was, after["properties"][name], f"{path}.{name}")
        for name in set(after.get("required", ())) - set(before.get("required", ())):
            found.append(f"{path}.{name}: newly required")
        if before.get("type") != after.get("type"):
            found.append(f"{path}: type {before.get('type')} became {after.get('type')}")
        for name, was in before.get("$defs", {}).items():
            if name in after.get("$defs", {}):
                found += breaking(was, after["$defs"][name], f"{path}.$defs.{name}")
    return found


def main() -> None:
    if sys.argv[1:] != ["--write"]:
        raise SystemExit("usage: python -m contracts.schemas --write")
    SNAPSHOTS.mkdir(exist_ok=True)
    for model in EVENT_PAYLOADS:
        (SNAPSHOTS / f"{model.event_type}.json").write_text(rendered(schema_of(model)))


if __name__ == "__main__":
    main()
