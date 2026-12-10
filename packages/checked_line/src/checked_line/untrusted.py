"""Outside text or model output: data, never instructions, and never a plain ``str``."""

from dataclasses import dataclass
from typing import final

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema


@final
@dataclass(frozen=True, slots=True, repr=False)
class UntrustedText:
    """A page's title or text, a feed entry's title, a model's free-text answer.

    Invariant: not a ``str`` subtype, so every API typed ``str`` (the tracer, log fields, published fields) refuses it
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


def _serialize(value: UntrustedText) -> str:
    """Wire form: the raw string (the evidence topic carries it to the judging services)."""
    return value.untrusted_str()
