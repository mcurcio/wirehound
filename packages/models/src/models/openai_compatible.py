"""The ``ModelPort`` adapter for any OpenAI-compatible URL. Never sends a ``tools`` parameter."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, final

from openai import AsyncOpenAI, OpenAIError
from openai.types import CreateEmbeddingResponse
from openai.types.chat import ChatCompletion
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, SecretStr, ValidationError

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from models.port import JudgeDatum, JudgeTask, ModelError, Vector
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

_CALLS: Final = Counter("model_calls", "Model calls by what was asked and how it ended", ["call", "outcome"])

type _Call = Literal["embed", "judge"]

_ANSWERS_NOBODY: Final = frozenset({401, 404, 429, 503})
"""The statuses that speak of the endpoint and never of the text: a wrong key, a wrong model name or address, a limit
reached, out of service. Any other failure can be the text's: one too long, one that a filter turns down, one that the
model never ends its answer to."""


@final
@dataclass(frozen=True, slots=True)
class LangfuseTracing:
    """The operator's Langfuse project. It receives every call whole: the texts sent and the reply; of a judgement also
    the prompt's name and version and the ids it is about."""

    host: str
    public_key: str
    secret_key: SecretStr


# The client does not check a reply's form: these are what is used of one, checked.


class _Embedding(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    index: int
    embedding: tuple[FiniteFloat, ...] = Field(min_length=1)


class _Embeddings(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    data: tuple[_Embedding, ...]


class _Message(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    message: _Message
    finish_reason: str | None = None


class _Completion(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    choices: tuple[_Choice, ...] = Field(min_length=1)


class _InTime(AsyncOpenAI):
    """The client with a limit on each request from start to end. Its own limit counts each read, so a reply that
    trickles in would never end. And the limit is in here, not around the call: Langfuse's drop-in wraps the client's
    methods and records a call that fails, but not one that is cancelled from outside."""

    def __init__(self, seconds: float, *, base_url: str, api_key: str) -> None:
        super().__init__(base_url=base_url, api_key=api_key, timeout=None, max_retries=0)
        self._seconds = seconds

    async def request(self, *args: Any, **kwargs: Any) -> Any:
        async with asyncio.timeout(self._seconds):
            return await super().request(*args, **kwargs)


class OpenAICompatibleModels:
    """Satisfies ``models.port.ModelPort``. One call is one request, tried once and bounded by ``timeout_seconds`` from
    start to end: whoever asked decides when to ask again.

    A failure is ``refused`` when the model declines and ``malformed`` when the reply is not what was asked for. Without
    a reply it is ``unavailable`` when the endpoint says that it answers nobody now (:data:`_ANSWERS_NOBODY`), and
    ``unanswered`` otherwise: no answer in time, no connection, a page of a proxy in place of a reply, any other status.
    Also a 400: a proxy answers it to a wrong model name or a spent budget as well as to a text it will not take."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: SecretStr,
        judge_model: str,
        embed_model: str,
        timeout_seconds: float,
        tracing: LangfuseTracing | None,
    ) -> None:
        self._judge_model = judge_model
        self._embed_model = embed_model
        self._flush = _trace_to(tracing) if tracing else None
        self._trace: dict[str, Any] = {"langfuse_public_key": tracing.public_key} if tracing else {}
        self._client = _InTime(timeout_seconds, base_url=base_url, api_key=api_key.get_secret_value())

    async def aclose(self) -> None:
        """End the connections; with tracing on, first send the traces not yet sent. Nothing can be asked after it."""
        if self._flush:
            await asyncio.to_thread(self._flush)
        await self._client.close()

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        if not texts:
            return Ok(())
        reply = await self._ask(
            "embed",
            lambda: self._client.embeddings.create(
                model=self._embed_model,
                input=[readable(text) for text in texts],
                encoding_format="float",  # the client's default is base64, which not every endpoint speaks
                **self._trace,
            ),
            CreateEmbeddingResponse,
        )
        match reply:
            case Ok(value=answer):
                return _counted("embed", _vectors(answer, len(texts)))
            case Err():
                return reply

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        name, version = task.prompt.name, task.prompt.version
        trace = self._trace and {
            **self._trace,
            "name": name,
            "metadata": {**task.about, "prompt_name": name, "prompt_version": version},
        }
        reply = await self._ask(
            "judge",
            lambda: self._client.chat.completions.create(
                model=self._judge_model,
                messages=[
                    {"role": "system", "content": task.prompt.text},
                    {"role": "user", "content": _data_block(task.data)},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": task.answer.__name__,
                        "schema": _strict_schema(task.answer),
                        "strict": True,
                    },
                },
                **trace,
            ),
            ChatCompletion,
        )
        match reply:
            case Ok(value=answer):
                return _counted("judge", _answer(answer, task.answer))
            case Err():
                return reply

    async def _ask[R](self, call: _Call, send: Callable[[], Awaitable[object]], kind: type[R]) -> Result[R, ModelError]:
        """Log entries name the failure and never hold its message: an endpoint can repeat the request in it."""
        try:
            reply = await send()
        # From ValueError on: what the client or its tracing raise on a body that is no reply of this API.
        except (OpenAIError, TimeoutError, ValueError, TypeError, AttributeError, LookupError) as error:
            status = getattr(error, "status_code", None)
            failed: ModelError = "unavailable" if status in _ANSWERS_NOBODY else "unanswered"
            _LOG.warning("%s %s: %s%s", call, failed, type(error).__name__, f", status {status}" if status else "")
            return _counted(call, Err(failed))
        if not isinstance(reply, kind):
            _LOG.warning("%s unanswered: the endpoint's reply is not JSON", call)
            return _counted(call, Err("unanswered"))
        return Ok(reply)


def _counted[T](call: _Call, result: Result[T, ModelError]) -> Result[T, ModelError]:
    _CALLS.labels(call=call, outcome=result.error if isinstance(result, Err) else "ok").inc()
    return result


def _vectors(reply: CreateEmbeddingResponse, asked: int) -> Result[tuple[Vector, ...], ModelError]:
    """One vector per text, in the order of the texts, all of one length."""
    try:
        found = sorted(_Embeddings.model_validate(reply).data, key=lambda each: each.index)
    except ValidationError:
        return Err("malformed")
    if [each.index for each in found] != list(range(asked)) or len({len(each.embedding) for each in found}) != 1:
        return Err("malformed")
    return Ok(tuple(each.embedding for each in found))


def _answer[A: BaseModel](reply: ChatCompletion, answer: type[A]) -> Result[A, ModelError]:
    try:
        choice = _Completion.model_validate(reply).choices[0]
        if choice.message.refusal or choice.finish_reason == "content_filter":
            return Err("refused")
        return Ok(answer.model_validate_json(choice.message.content or ""))
    except ValidationError:
        return Err("malformed")


def _data_block(data: Mapping[str, JudgeDatum]) -> str:
    """JSON, so a text ends where its quotes end and cannot pose as another field."""
    return json.dumps({name: _datum(datum) for name, datum in data.items()}, ensure_ascii=False, indent=1)


def _datum(datum: JudgeDatum) -> str | list[str]:
    match datum:
        case UntrustedText():
            return readable(datum)
        case datetime():
            return datum.isoformat()
        case tuple():
            return [str(each) for each in datum]
        case _:
            return str(datum)


def _strict_schema(answer: type[BaseModel]) -> dict[str, object]:
    """``answer``'s JSON schema in the subset that structured output takes: every object closed, every property
    required, no defaults."""
    schema = _strict(answer.model_json_schema())
    assert isinstance(schema, dict)  # noqa: S101 - narrows the type: an object stays one
    return schema


def _strict(node: object) -> object:
    if isinstance(node, list):
        return [_strict(each) for each in node]
    if not isinstance(node, dict):
        return node
    strict: dict[str, object] = {key: _strict(value) for key, value in node.items() if key != "default"}
    if isinstance(properties := node.get("properties"), dict) and node.get("type") == "object":
        strict |= {
            "properties": {name: _strict(value) for name, value in properties.items()},
            "required": list(properties),
            "additionalProperties": False,
        }
    return strict


def _trace_to(tracing: LangfuseTracing) -> Callable[[], None]:
    """Have Langfuse's drop-in trace every call of this process; answers what sends the rest of the traces.

    Imported here and not above: the import alone replaces the OpenAI client's methods, also where tracing is off."""
    import langfuse.openai  # noqa: F401
    from langfuse import Langfuse

    logging.getLogger("langfuse").addFilter(_holds_no_reply)
    return Langfuse(
        base_url=tracing.host, public_key=tracing.public_key, secret_key=tracing.secret_key.get_secret_value()
    ).shutdown


def _holds_no_reply(record: logging.LogRecord) -> bool:
    """The drop-in logs a failed call as the exception itself, with what the endpoint said; ``_ask`` logs it without."""
    return not isinstance(record.msg, Exception)
