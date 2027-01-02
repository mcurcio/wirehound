"""A judgement's wire form: the instructions (the prompt and the answer's schema, for an endpoint that drops
``response_format``) and the data block, as ``openai_compatible.OpenAICompatibleModels.judge`` sends them. Pure: what a
trace records of a call, and what an eval set's item holds."""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Final

from pydantic import BaseModel

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from models.port import JudgeDatum, SentCall


def sent(prompt: str, data: Mapping[str, JudgeDatum], answer: type[BaseModel]) -> SentCall:
    """A judgement as it is sent: ``prompt`` with ``answer``'s schema, and the data block."""
    return SentCall(instructions=instructions(prompt, strict_schema(answer)), data=data_block(data))


def instructions(prompt: str, schema: dict[str, object]) -> str:
    """The prompt, and the answer's form for an endpoint that drops ``response_format``."""
    return (
        f"{prompt.rstrip()}\n\n"
        "Reply with only one JSON object, with no prose and no code fence around it. It must match this JSON schema:\n"
        f"{json.dumps(schema, ensure_ascii=False)}"
    )


def data_block(data: Mapping[str, JudgeDatum]) -> str:
    """JSON, so a text ends where its quotes end and cannot pose as another field; nested data stays nested."""
    return json.dumps({name: _datum(datum) for name, datum in data.items()}, ensure_ascii=False, indent=1)


type _Json = str | bool | list[_Json] | dict[str, _Json] | None


def _datum(datum: JudgeDatum) -> _Json:
    match datum:
        case UntrustedText():
            return readable(datum)
        case bool() | None:
            return datum
        case datetime():
            return datum.isoformat()
        case tuple():
            return [_datum(each) for each in datum]
        case Mapping():
            return {name: _datum(each) for name, each in datum.items()}
        case _:
            return str(datum)


def strict_schema(answer: type[BaseModel]) -> dict[str, object]:
    """``answer``'s JSON schema in the subset that structured output takes: every object closed, every property
    required, no defaults, and a choice of shapes as ``anyOf`` with no ``discriminator`` (structured output refuses
    ``oneOf``, which pydantic writes for a discriminated union). A shape's tag is a one-value ``enum``, not ``const``,
    so the shapes stay told apart in the keywords every endpoint takes."""
    schema = _strict(answer.model_json_schema())
    assert isinstance(schema, dict)  # noqa: S101 - narrows the type: an object stays one
    return schema


_ONE_OF: Final = "oneOf"
_ANY_OF: Final = "anyOf"
_DROPPED: Final = frozenset({"default", "discriminator"})
"""Keywords structured output does not take."""


def _strict(node: object) -> object:
    if isinstance(node, list):
        return [_strict(each) for each in node]
    if not isinstance(node, dict):
        return node
    strict: dict[str, object] = {
        _ANY_OF if key == _ONE_OF else key: _strict(value) for key, value in node.items() if key not in _DROPPED
    }
    if "const" in strict:
        strict["enum"] = [strict.pop("const")]
    if isinstance(properties := node.get("properties"), dict) and node.get("type") == "object":
        strict |= {
            "properties": {name: _strict(value) for name, value in properties.items()},
            "required": list(properties),
            "additionalProperties": False,
        }
    return strict
