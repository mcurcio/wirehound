"""The checked line: the only outside-derived text the service ever publishes (headlines; M2 apply notes).

The rules align with the consumer-side check a chat agent runs before it sends a line, so the two agree.
"""

from typing import Final, Literal, final

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from checked_line._witness import Witness
from checked_line.untrusted import UntrustedText
from primitives.result import Result

MAX_WORDS: Final = 18
"""A checked line has at most this many words: the same limit in the feed and in chat texts (tech §6)."""

type LineRefusal = Literal["empty", "too-long", "link-or-host", "markup", "mention", "directive", "multi-line"]


@final
class CheckedLine(str):
    """A single line that passed :func:`check_line`. Only ``check_line`` holds the witness its constructor needs.

    On every read from the wire (Pydantic) the check runs again, so a stored or received value that no longer passes
    is refused, never trusted.
    """

    __slots__ = ()

    def __new__(cls, value: str, witness: Witness) -> "CheckedLine":
        raise NotImplementedError

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type[object], handler: GetCoreSchemaHandler) -> CoreSchema:
        """Validate a JSON string by running :func:`check_line` again; serialise as the string."""
        return core_schema.no_info_after_validator_function(_revalidate, core_schema.str_schema())


def check_line(raw: UntrustedText) -> Result[CheckedLine, LineRefusal]:
    """Trim and check one line. Refusals, first that applies:

    ``empty`` nothing left after trimming; ``multi-line`` a line break; ``too-long`` over :data:`MAX_WORDS` words;
    ``markup`` HTML or Markdown markup; ``link-or-host`` a URL or a bare host name; ``mention`` an ``@`` handle;
    ``directive`` text addressed to a model or agent (instruction phrasing). Pure; no I/O.
    """
    raise NotImplementedError


def _revalidate(value: str) -> CheckedLine:
    """Pydantic's after-validator: ``check_line`` on the decoded string; a refusal raises ``ValueError``."""
    raise NotImplementedError
