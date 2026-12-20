"""What setup does with one object, given every object Langfuse holds under its identity. Pure: no I/O.

Identity is the name: there is no managed-by marker, and removing an object from ``rubric`` never deletes it in
Langfuse. A name Langfuse does not keep unique that matches more than one object is ``duplicate``: none is touched."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, final


@final
@dataclass(frozen=True, slots=True)
class Existing:
    """An object Langfuse holds under the identity a step looks for."""

    id: str
    fields: Mapping[str, object]


@final
@dataclass(frozen=True, slots=True)
class Decision:
    """What a step does with one object; ``existing_id`` names the object to update or keep."""

    verb: Literal["create", "update", "keep", "duplicate"]
    existing_id: str | None


def json_read_back(value: object) -> object:
    """``value`` as JSON reads it back (lists, not tuples): how Langfuse returns it."""
    return json.loads(json.dumps(value))


def decide(desired: Mapping[str, object], found: Sequence[Existing], *, compared: frozenset[str]) -> Decision:
    """None found: create. More than one: duplicate. One: update when a compared field differs from ``desired``, else
    keep; an empty ``compared`` keeps it (create if absent). Values are compared as JSON reads them back."""
    if not found:
        return Decision("create", None)
    if len(found) > 1:
        return Decision("duplicate", None)
    (existing,) = found
    differs = any(json_read_back(desired.get(name)) != json_read_back(existing.fields.get(name)) for name in compared)
    return Decision("update" if differs else "keep", existing.id)
