"""Outside text or model output: data, never instructions, and never a plain ``str``."""

import re
from dataclasses import dataclass
from typing import Final, final

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema


@final
@dataclass(frozen=True, slots=True, repr=False)
class UntrustedText:
    """A page's title or text, a feed entry's title, a model's free-text answer.

    Invariant: not a ``str`` subtype, so every API typed ``str`` (log fields, published fields) refuses it
    at type-check time. ``repr`` shows only the length, so it never leaks into logs by accident. On the wire
    (Pydantic) it is a JSON string.
    """

    _text: str

    def untrusted_str(self) -> str:
        """The raw text, for exactly two uses: ``check_line`` and a prompt's data block. Grep for this name."""
        return self._text

    def __repr__(self) -> str:
        """``UntrustedText(<n> chars)``; never the text."""
        return f"UntrustedText({len(self._text)} chars)"

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type[object], handler: GetCoreSchemaHandler) -> CoreSchema:
        """Validate from a JSON string (or, in Python, an instance); serialise back to that string."""
        from_string = core_schema.no_info_after_validator_function(cls, core_schema.str_schema())
        return core_schema.json_or_python_schema(
            json_schema=from_string,
            python_schema=core_schema.union_schema([core_schema.is_instance_schema(cls), from_string]),
            serialization=core_schema.plain_serializer_function_ser_schema(
                _serialize, return_schema=core_schema.str_schema()
            ),
        )


_UNSTORABLE: Final = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def storable(text: str) -> str:
    """``text`` without the characters no record or document of ours can hold: controls but tab and line breaks
    (Postgres takes no NUL, XML none of them), lone surrogates (no UTF-8) and XML's two noncharacters. The one rule for
    every place outside text is written to; refusing such a text would stall its topic."""
    return _UNSTORABLE.sub("", text)


def storable_json(data: object) -> object:
    """``data``, as ``json`` reads it, with every string in it :func:`storable`. For a model's structured answer, whose
    texts are kept as JSON: Postgres refuses a NUL there too."""
    match data:
        case str():
            return storable(data)
        case dict():
            return {name: storable_json(value) for name, value in data.items()}
        case list():
            return [storable_json(value) for value in data]
        case _:
            return data


def _serialize(value: UntrustedText) -> str:
    """Wire form: the raw string (the evidence topic carries it to the judging services)."""
    return value.untrusted_str()
