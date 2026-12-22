"""The ``ModelPort`` adapter for any OpenAI-compatible URL. Never sends a ``tools`` parameter."""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

from openai import AsyncOpenAI, OpenAIError
from openai.types import CreateEmbeddingResponse
from openai.types.chat import ChatCompletion, ChatCompletionMessageParam
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, SecretStr, ValidationError

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from models.port import TRACE_GROUP, TRACE_SESSION, JudgeDatum, JudgeTask, ModelError, SentCall, Vector
from observability.tracing import LangfuseProject, trace_attributes, trace_openai, trace_score
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

_CALLS: Final = Counter("model_calls", "Model calls by what was asked and how it ended", ["call", "outcome"])
_ASKED_AGAIN: Final = Counter("model_judge_asked_again", "Judgements whose first answer did not fit, asked once more")

type _Call = Literal["embed", "judge"]

_ANSWERS_NOBODY: Final = frozenset({401, 404, 429, 503})
"""The statuses that speak of the endpoint and never of the text: a wrong key, a wrong model name or address, a limit
reached, out of service. Any other failure can be the text's: one too long, one that a filter turns down, one that the
model never ends its answer to."""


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
    start to end: whoever asked decides when to ask again. One exception, for a judgement: when the model answers with
    a text that is not the answer asked for, it is asked once more, shown what was wrong (:meth:`judge`).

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
        embed_model: str | None,
        timeout_seconds: float,
        tracing: LangfuseProject | None,
    ) -> None:
        """``tracing``: ``observability.tracing.TracingSettings.project()``; ``None`` traces nothing. ``embed_model``:
        ``None`` where nothing is embedded (every embedding is then ``unavailable``)."""
        self._judge_model = judge_model
        self._embed_model = embed_model
        self._tracing = tracing
        self._flush = trace_openai(tracing) if tracing else None
        self._trace: dict[str, Any] = {"langfuse_public_key": tracing.public_key} if tracing else {}
        self._attributes: Callable[..., AbstractContextManager[object]] = (
            trace_attributes if tracing else lambda **_: nullcontext()
        )
        self._client = _InTime(timeout_seconds, base_url=base_url, api_key=api_key.get_secret_value())

    async def aclose(self) -> None:
        """End the connections; with tracing on, first send the traces not yet sent. Nothing can be asked after it."""
        if self._flush:
            await asyncio.to_thread(self._flush)
        await self._client.close()

    def note(self, about: Mapping[str, str], *, name: str, kept: bool, comment: str | None) -> None:
        """``port.TraceNotes``: a score on the decision's trace, with tracing on and ``about`` naming one."""
        if self._tracing and (trace := _trace_id(about)):
            trace_score(self._tracing, trace_id=trace["trace_id"], name=name, kept=kept, comment=comment)

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        if not texts:
            return Ok(())
        if self._embed_model is None:
            return Err("unavailable")
        embed_model = self._embed_model
        reply = await self._ask(
            "embed",
            lambda: self._client.embeddings.create(
                model=embed_model,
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
                return _counted("embed", reply)

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        """Asks for the answer three ways, since not every endpoint honours ``response_format`` (some drop it, and the
        model then answers free text): the strict JSON schema in ``response_format``, the same schema in the
        instructions (:func:`sent`), and a reply read tolerantly, where the JSON object in it that fits is the answer.
        A text that does not fit, or that holds two different objects that fit, is sent back once, with what was
        wrong; a second that does not fit is ``malformed``."""
        name, version = task.prompt.name, task.prompt.version
        trace = self._trace and {
            **self._trace,
            "name": name,
            "metadata": {**task.about, "prompt_name": name, "prompt_version": version},
            **_trace_id(task.about),
        }
        with self._attributes(session_id=task.about.get(TRACE_SESSION), tags=(name,)):
            return await self._answered(sent(task.prompt.text, task.data, task.answer), task.answer, trace)

    async def replay[A: BaseModel](self, call: SentCall, answer: type[A], *, name: str) -> Result[A, ModelError]:
        """``port.ReplayPort``: ``call`` sent again to this adapter's judge model, read as :meth:`judge` reads a reply.
        Traced, when tracing is on, under ``name`` and in whatever trace is current."""
        trace = self._trace and {**self._trace, "name": name}
        return await self._answered(call, answer, trace)

    async def _answered[A: BaseModel](
        self, call: SentCall, answer: type[A], trace: Mapping[str, Any]
    ) -> Result[A, ModelError]:
        schema = _strict_schema(answer)
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": call.instructions},
            {"role": "user", "content": call.data},
        ]
        first = await self._judged(answer, schema, messages, trace)
        if not isinstance(first, _Unfit):
            return _counted("judge", first)
        _ASKED_AGAIN.inc()
        _LOG.info("judge: the answer did not fit its schema, asked once more")
        again = await self._judged(
            answer,
            schema,
            [*messages, {"role": "assistant", "content": first.text}, {"role": "user", "content": _retry(first)}],
            trace,
        )
        return _counted("judge", Err("malformed") if isinstance(again, _Unfit) else again)

    async def _judged[A: BaseModel](
        self,
        answer: type[A],
        schema: dict[str, object],
        messages: list[ChatCompletionMessageParam],
        trace: Mapping[str, Any],
    ) -> "Result[A, ModelError] | _Unfit":
        reply = await self._ask(
            "judge",
            lambda: self._client.chat.completions.create(
                model=self._judge_model,
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": answer.__name__, "schema": schema, "strict": True},
                },
                **trace,
            ),
            ChatCompletion,
        )
        match reply:
            case Ok(value=completion):
                return _answer(completion, answer)
            case Err():
                return reply

    async def _ask[R](self, call: _Call, send: Callable[[], Awaitable[object]], kind: type[R]) -> Result[R, ModelError]:
        """Log entries name the failure and never hold its message: an endpoint can repeat the request in it. Counts
        nothing: whoever calls it counts the call once it has ended."""
        try:
            reply = await send()
        # From ValueError on: what the client or its tracing raise on a body that is no reply of this API.
        except (OpenAIError, TimeoutError, ValueError, TypeError, AttributeError, LookupError) as error:
            status = getattr(error, "status_code", None)
            failed: ModelError = "unavailable" if status in _ANSWERS_NOBODY else "unanswered"
            _LOG.warning("%s %s: %s%s", call, failed, type(error).__name__, f", status {status}" if status else "")
            return Err(failed)
        if not isinstance(reply, kind):
            _LOG.warning("%s unanswered: the endpoint's reply is not JSON", call)
            return Err("unanswered")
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


@dataclass(frozen=True, slots=True)
class _Unfit:
    """The model answered a text that is not the answer: worth asking once more, shown ``problem``."""

    text: str
    problem: str


def _answer[A: BaseModel](reply: ChatCompletion, answer: type[A]) -> Result[A, ModelError] | _Unfit:
    """A cut-off answer (``length``) and an empty one are ``malformed`` at once: neither is a wrong form to correct."""
    try:
        choice = _Completion.model_validate(reply).choices[0]
    except ValidationError:
        return Err("malformed")
    if choice.message.refusal or choice.finish_reason == "content_filter":
        return Err("refused")
    text = choice.message.content or ""
    try:
        return Ok(_read(text, answer))
    except _NoAnswer as error:
        if not text.strip() or choice.finish_reason == "length":
            return Err("malformed")
        return _Unfit(text, error.problem)


class _NoAnswer(Exception):
    """The text holds no one answer; ``problem`` says why, as the model is told it."""

    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


_TRIED_OBJECTS: Final = 64
"""How many places in a reply a JSON object is looked for at, at most: each look reads on to that object's end."""


def _read[A: BaseModel](text: str, answer: type[A]) -> A:
    """``text`` as ``answer``, or else the one answer the JSON objects in it hold: a model whose endpoint dropped
    ``response_format`` may wrap its answer in prose or a code fence. Every object in it that is an answer must be the
    same answer, since which one is meant cannot be told: a model may quote one from its data or an example, or weigh
    one it then rejects. Raises with the error of the whole text when it holds no JSON object, else with that of the
    first object found, or with the count of the different answers."""
    try:
        return answer.model_validate_json(text)
    except ValidationError as whole:
        fits: list[A] = []
        first: ValidationError | None = None
        for found in _objects(text):
            try:
                fit = answer.model_validate_json(found)
            except ValidationError as error:
                first = first or error
            else:
                if fit not in fits:
                    fits.append(fit)
        if len(fits) == 1:
            return fits[0]
        if fits:
            raise _NoAnswer(
                f"- the answer: the reply holds {len(fits)} different JSON objects that match the schema"
            ) from None
        raise _NoAnswer(_problem(first or whole)) from None


def _objects(text: str) -> Iterator[str]:
    """Each JSON object in ``text``, outermost, in order."""
    decoder, start, tried = json.JSONDecoder(), text.find("{"), 0
    while start != -1 and tried < _TRIED_OBJECTS:
        tried += 1
        try:
            found, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError as error:
            # Up to where it broke, the text is inside the broken object: an object there is one of its parts.
            start = text.find("{", max(error.pos, start + 1))
            continue
        except (ValueError, RecursionError):  # a number too long, or nested deeper than the decoder goes
            start = text.find("{", start + 1)
            continue
        if isinstance(found, dict):
            yield text[start:end]
        start = text.find("{", end)


_SHOWN_ERRORS: Final = 10


def _problem(error: ValidationError) -> str:
    """What was wrong, by place, without the values the text holds. A place can be a key the model wrote itself (an
    unknown one): that goes back only to the same model."""
    lines = [
        f"- {'.'.join(str(part) for part in each['loc']) or 'the answer'}: {each['msg']}"
        for each in error.errors(include_url=False, include_input=False, include_context=False)[:_SHOWN_ERRORS]
    ]
    return "\n".join(lines)


def _retry(unfit: _Unfit) -> str:
    return (
        "Your reply is not the JSON object asked for:\n"
        f"{unfit.problem}\n"
        "Reply again with only that JSON object, matching the schema in the instructions: no prose, no code fence."
    )


def _trace_id(about: Mapping[str, str]) -> dict[str, str]:
    """The trace ``about`` names (``port.TRACE_GROUP``), as Langfuse takes it: 32 lowercase hex digits. A group that is
    not a UUID is left out, and the call gets a trace of its own."""
    if (group := about.get(TRACE_GROUP)) is not None:
        with contextlib.suppress(ValueError):
            return {"trace_id": UUID(group).hex}
    return {}


def sent(prompt: str, data: Mapping[str, JudgeDatum], answer: type[BaseModel]) -> SentCall:
    """A judgement as :meth:`OpenAICompatibleModels.judge` sends it: ``prompt`` with ``answer``'s schema, and the data
    block. Pure: what a trace records of a call, and what an eval set's item holds."""
    return SentCall(instructions=_instructions(prompt, _strict_schema(answer)), data=_data_block(data))


def _instructions(prompt: str, schema: dict[str, object]) -> str:
    """The prompt, and the answer's form for an endpoint that drops ``response_format``."""
    return (
        f"{prompt.rstrip()}\n\n"
        "Reply with only one JSON object, with no prose and no code fence around it. It must match this JSON schema:\n"
        f"{json.dumps(schema, ensure_ascii=False)}"
    )


def _data_block(data: Mapping[str, JudgeDatum]) -> str:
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
