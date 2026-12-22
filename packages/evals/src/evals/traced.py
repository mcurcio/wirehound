"""What a traced model call holds, read from Langfuse's observation as the models adapter records it: the input is
the messages sent (``[0]`` the instructions, ``[1]`` the data block, as JSON text), the output the model's message,
the metadata the call's ``about`` with ``prompt_name`` and ``prompt_version``. Pure: no I/O. The rubric's judge
rules read the same places (``rubric.VariableSource``)."""

import json
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from models.port import SentCall


def sent_call(raw_input: object) -> SentCall | None:
    """The call as it was sent, or ``None`` when its input cannot be read."""
    try:
        messages: Any = json.loads(raw_input) if isinstance(raw_input, str) else raw_input
        instructions, data = messages[0]["content"], messages[1]["content"]
    except (ValueError, TypeError, LookupError):
        return None
    if not (isinstance(instructions, str) and isinstance(data, str)):
        return None
    return SentCall(instructions=instructions, data=data)


def data_block(raw_input: object) -> dict[str, Any] | None:
    """The data block a call was sent, as JSON, or ``None`` when it cannot be read."""
    call = sent_call(raw_input)
    if call is None:
        return None
    try:
        data = json.loads(call.data)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def reply(raw_output: object) -> str | None:
    """The text of the model's message, or ``None`` when it cannot be read."""
    try:
        output: Any = json.loads(raw_output) if isinstance(raw_output, str) else raw_output
        content = output["content"]
    except (ValueError, TypeError, LookupError):
        return None
    return content if isinstance(content, str) else None


def metadata(raw: object) -> Mapping[str, object]:
    """The call's metadata, or nothing when it is not an object."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def cursors(fetch: Callable[[str | None], Any]) -> Iterator[Any]:
    """Every row of a cursor-paged list of the public API."""
    cursor: str | None = None
    while True:
        response = fetch(cursor)
        yield from response.data
        cursor = getattr(response.meta, "cursor", None)
        if not cursor or not response.data:
            return
