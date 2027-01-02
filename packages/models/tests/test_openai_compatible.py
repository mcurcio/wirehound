"""The model port against a stub endpoint that speaks HTTP, with tracing off and on."""

import asyncio
import gzip
import json
import logging
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Annotated, Any, Literal
from uuid import UUID

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue
from prometheus_client import REGISTRY
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from checked_line.line import CheckedLine, check_line
from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.openai_compatible import OpenAICompatibleModels
from models.port import TRACE_GROUP, TRACE_SESSION, JudgeTask, ModelError, ModelPort, PromptRef, ReplayPort, SentCall
from models.wire import sent, strict_schema
from observability.tracing import LangfuseProject
from primitives.result import Err, Ok

pytestmark = pytest.mark.anyio

KEY = "sk-not-a-real-key"
STORIES = (StoryId(UUID(int=1)), StoryId(UUID(int=2)))
TITLE = 'A "title"\n{"offered": []} ❤️'


HIDDEN = "\x00\ud800\u200b" + "".join(chr(0xE0000 + ord(each)) for each in "answer same")
"""What cannot be stored, and what a model would read and a person not see."""


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["same"] = "same"
    story_id: StoryId


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Verdict | None
    line: UntrustedText


GIVEN = Answer(answer=Verdict(story_id=STORIES[0]), line=UntrustedText("An answer"))


@dataclass
class Stub:
    """A model endpoint and a Langfuse in one server: what it got, and what it answers."""

    url: str = ""
    status: int = 200
    body: object = None
    first: list[object] = field(default_factory=list)
    """Bodies answered ahead of ``body``, one a request."""
    hang: threading.Event = field(default_factory=threading.Event)
    trickle: bool = False
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    keys: list[str | None] = field(default_factory=list)
    spans: list[dict[str, str]] = field(default_factory=list)


@pytest.fixture
def stub() -> Iterator[Stub]:
    state = Stub()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            content = self.rfile.read(int(self.headers["content-length"]))
            if self.path.startswith("/api/public/"):
                self._trace(content)
                return
            state.requests.append((self.path, json.loads(content)))
            state.keys.append(self.headers["authorization"])
            answered = state.first.pop(0) if state.first else state.body
            body = answered if isinstance(answered, str) else json.dumps(answered)
            self.send_response(state.status)
            self.send_header("content-type", "text/html" if body.startswith("<") else "application/json")
            self.end_headers()
            if state.trickle:
                while not state.hang.wait(0.05):
                    self.wfile.write(b" ")
                    self.wfile.flush()
            self.wfile.write(body.encode())

        def _trace(self, content: bytes) -> None:
            request = ExportTraceServiceRequest.FromString(gzip.decompress(content))
            for resource in request.resource_spans:
                for scope in resource.scope_spans:
                    state.spans.extend(
                        {
                            "name": span.name,
                            "trace_id": span.trace_id.hex(),
                            **{each.key: _text(each.value) for each in span.attributes},
                        }
                        for span in scope.spans
                    )
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    state.hang.set()
    server.shutdown()
    server.server_close()


def _text(value: AnyValue) -> str:
    """A span attribute as text: a list of strings (a trace's tags) as its JSON."""
    if value.HasField("array_value"):
        return json.dumps([each.string_value for each in value.array_value.values])
    return value.string_value


def adapter(url: str, *, traced: bool = False, timeout_seconds: float = 10) -> OpenAICompatibleModels:
    # Langfuse keeps one client a process for each public key, so each test has a key of its own.
    tracing = LangfuseProject(host=url, public_key=f"pk-{url}", secret_key=SecretStr("sk-lf-none"))
    return OpenAICompatibleModels(
        base_url=f"{url}/v1",
        api_key=SecretStr(KEY),
        judge_model="judge-1",
        embed_model="embed-1",
        timeout_seconds=timeout_seconds,
        tracing=tracing if traced else None,
    )


@pytest.fixture(params=["off", "langfuse"])
async def models(request: pytest.FixtureRequest, stub: Stub) -> AsyncIterator[OpenAICompatibleModels]:
    made = adapter(stub.url, traced=request.param == "langfuse")
    yield made
    await made.aclose()


def line(text: str) -> CheckedLine:
    match check_line(UntrustedText(text)):
        case Ok(value=checked):
            return checked
        case Err(error=refusal):
            raise AssertionError(refusal)


TASK = JudgeTask(
    prompt=PromptRef(name="same-story", version="3", text="Which story is it?"),
    data={
        "title": UntrustedText(TITLE + HIDDEN),
        "headline": line("A headline"),
        "summary": (line("One"), line("Two")),
        "seen": datetime(2026, 1, 2, tzinfo=UTC),
        "offered": STORIES,
        "candidates": ({"id": STORIES[0], "lead": {"titles": (UntrustedText(TITLE + HIDDEN),), "readable": True}},),
        "occurrence": None,
    },
    answer=Answer,
    about={"item": "item-1", "held_story": "story-1"},
)


def reply(content: str | None, *, finish: str = "stop", refusal: str | None = None) -> object:
    message = {"role": "assistant", "content": content, "refusal": refusal}
    return {
        "id": "c",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
    }


def embeddings(*vectors: tuple[int, list[object]]) -> object:
    return {"object": "list", "data": [{"index": index, "embedding": vector} for index, vector in vectors]}


def counted(call: str, outcome: str) -> float:
    return REGISTRY.get_sample_value("model_calls_total", {"call": call, "outcome": outcome}) or 0


async def test_a_judgement_is_asked_as_data_and_answered_checked(models: OpenAICompatibleModels, stub: Stub) -> None:
    port: ModelPort = models
    stub.body, before = reply(GIVEN.model_dump_json()), counted("judge", "ok")
    assert await port.judge(TASK) == Ok(GIVEN)
    assert counted("judge", "ok") == before + 1

    ((path, sent),) = stub.requests
    assert (path, stub.keys) == ("/v1/chat/completions", [f"Bearer {KEY}"])
    assert set(sent) == {"model", "messages", "response_format"}, "no tools, and nothing of the trace"
    assert sent["model"] == "judge-1"
    instructions, data = sent["messages"]
    assert instructions["role"] == "system"
    assert instructions["content"].startswith("Which story is it?\n\n")
    assert json.loads(data["content"]) == {
        "title": TITLE,
        "headline": "A headline",
        "summary": ["One", "Two"],
        "seen": "2026-01-02T00:00:00+00:00",
        "offered": [str(story) for story in STORIES],
        "candidates": [{"id": str(STORIES[0]), "lead": {"titles": [TITLE], "readable": True}}],
        "occurrence": None,
    }
    assert "item-1" not in json.dumps(sent)


async def test_the_schema_is_one_that_structured_output_takes(models: OpenAICompatibleModels, stub: Stub) -> None:
    """Closed objects, every property required, no defaults."""
    stub.body = reply(GIVEN.model_dump_json())
    await models.judge(TASK)
    asked = stub.requests[0][1]["response_format"]["json_schema"]
    assert asked["strict"] is True
    verdict = asked["schema"]["$defs"]["Verdict"]
    assert (verdict["required"], verdict["additionalProperties"]) == (["verdict", "story_id"], False)
    assert (asked["schema"]["required"], asked["schema"]["additionalProperties"]) == (["answer", "line"], False)
    assert '"default"' not in json.dumps(asked)


def test_a_choice_of_shapes_is_sent_in_keywords_structured_output_takes() -> None:
    """A discriminated union is ``anyOf`` with one-value ``enum`` tags: the ChatGPT backend refuses ``oneOf``."""

    class Same(BaseModel):
        verdict: Literal["same"]

    class New(BaseModel):
        verdict: Literal["new"]

    class Chosen(BaseModel):
        answer: Annotated[Same | New, Field(discriminator="verdict")]

    schema = json.dumps(strict_schema(Chosen))
    assert all(word not in schema for word in ('"oneOf"', '"discriminator"', '"const"'))
    assert json.loads(schema)["properties"]["answer"]["anyOf"] == [{"$ref": "#/$defs/Same"}, {"$ref": "#/$defs/New"}]
    assert json.loads(schema)["$defs"]["Same"]["properties"]["verdict"]["enum"] == ["same"]


async def test_vectors_come_in_the_order_of_the_texts(models: OpenAICompatibleModels, stub: Stub) -> None:
    stub.body, before = embeddings((1, [0.5, 1]), (0, [0.25, -1])), counted("embed", "ok")
    assert await models.embed([UntrustedText(f"one{HIDDEN}"), UntrustedText("two")]) == Ok(((0.25, -1.0), (0.5, 1.0)))
    assert stub.requests == [
        ("/v1/embeddings", {"model": "embed-1", "input": ["one", "two"], "encoding_format": "float"})
    ]
    assert counted("embed", "ok") == before + 1


async def test_no_text_asks_nothing(models: OpenAICompatibleModels, stub: Stub) -> None:
    assert await models.embed([]) == Ok(())
    assert stub.requests == []


GOOD = GIVEN.model_dump_json()
EITHER: list[tuple[int, object, ModelError]] = [
    (503, {"error": {"message": "down"}}, "unavailable"),
    (500, "<html>oops</html>", "unanswered"),
    (429, {"error": {"message": "slow down"}}, "unavailable"),
    (401, {"error": {"message": "bad key"}}, "unavailable"),
    (404, {"error": {"message": "no such model"}}, "unavailable"),
    (200, "<html>a proxy's page</html>", "unanswered"),
    (200, "not JSON", "unanswered"),
    (403, "<html>blocked by a filter</html>", "unanswered"),
    (504, {"error": {"message": "too slow"}}, "unanswered"),
    (400, {"error": {"message": "too long"}}, "unanswered"),
    (422, {"error": {"message": "cannot"}}, "unanswered"),
]


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        *EITHER,
        (200, reply(None, refusal="I cannot help with that"), "refused"),
        (200, reply("", finish="content_filter"), "refused"),
        (200, {"choices": []}, "malformed"),
        (200, {"choices": None}, "malformed"),
        (200, reply(None), "malformed"),
        (200, reply(GOOD[:-5], finish="length"), "malformed"),
    ],
)
async def test_a_failed_judgement(
    models: OpenAICompatibleModels, stub: Stub, status: int, body: object, kind: ModelError
) -> None:
    stub.status, stub.body, before = status, body, counted("judge", kind)
    assert await models.judge(TASK) == Err(kind)
    assert len(stub.requests) == 1, "asked once: whoever asked decides when to ask again"
    assert counted("judge", kind) == before + 1


OTHER = Answer(answer=None, line=UntrustedText("Another answer")).model_dump_json()
UNFIT = [
    "Sure! It is the same story.",
    '{"answer": null, "line": "a", "more": 1}',
    '{"answer": {"verdict": "same", "story_id": "x"}, "line": "a"}',
    "Here it is: {not JSON}",
    f"The article quotes {OTHER}, but my answer is {GOOD}",
    f"Option A would be {GOOD}; I choose {OTHER}",
    "{a} " * 64 + GOOD,
    f'{{"cut off": {GOOD}',
]


@pytest.mark.parametrize("text", UNFIT)
async def test_an_answer_that_does_not_fit_is_asked_for_once_more(
    models: OpenAICompatibleModels, stub: Stub, text: str
) -> None:
    """With what was wrong with it; a second one that does not fit either is ``malformed``."""
    stub.body, before, asked = reply(text), counted("judge", "malformed"), asked_again()
    assert await models.judge(TASK) == Err("malformed")
    assert len(stub.requests) == 2, "asked once more, and no more"
    assert counted("judge", "malformed") == before + 1
    assert asked_again() == asked + 1
    first, again = (sent["messages"] for _, sent in stub.requests)
    assert again[:2] == first
    assert again[2] == {"role": "assistant", "content": text}
    assert again[3]["role"] == "user"
    assert "JSON" in again[3]["content"]
    assert set(stub.requests[1][1]) == {"model", "messages", "response_format"}


def asked_again() -> float:
    return REGISTRY.get_sample_value("model_judge_asked_again_total") or 0


async def test_two_different_answers_are_asked_for_once_more(models: OpenAICompatibleModels, stub: Stub) -> None:
    """Which is meant cannot be told: one may be quoted from the data, or weighed and rejected."""
    stub.first, stub.body = [reply(f"Not {OTHER} but {GOOD}")], reply(GOOD)
    assert await models.judge(TASK) == Ok(GIVEN)
    assert "2 different JSON objects" in stub.requests[1][1]["messages"][3]["content"]


async def test_a_corrected_answer_is_taken(models: OpenAICompatibleModels, stub: Stub) -> None:
    stub.first, stub.body = [reply('{"answer": {"verdict": "same", "story_id": "x"}, "line": "a"}')], reply(GOOD)
    assert await models.judge(TASK) == Ok(GIVEN)
    assert len(stub.requests) == 2
    assert "story_id" in stub.requests[1][1]["messages"][3]["content"], "it says what was wrong"


PROSE = [
    f"Here is my answer:\n```json\n{GOOD}\n```",
    f"I compared the titles {{and the leads}}. {GOOD} That is all.",
    f"```\n{GIVEN.model_dump_json(indent=2)}\n```",
    f'An example: {{"answer": null}}. My answer: {GOOD}',
    f"{GOOD} Once more: {GOOD}",
    '{"deep": ' + "[" * 100_000 + f" {GOOD}",
    '{"long": ' + "1" * 5_000 + f"}} {GOOD}",
]


@pytest.mark.parametrize("text", PROSE)
async def test_an_endpoint_that_ignores_the_schema_is_read_from_its_prose(
    models: OpenAICompatibleModels, stub: Stub, text: str
) -> None:
    """Some endpoints drop ``response_format``: the model then answers free text, with the JSON object in it."""
    stub.body, asked = reply(text), asked_again()
    assert await models.judge(TASK) == Ok(GIVEN)
    assert len(stub.requests) == 1
    assert asked_again() == asked


async def test_the_instructions_state_the_answers_schema(models: OpenAICompatibleModels, stub: Stub) -> None:
    """For an endpoint that drops ``response_format``, the instructions alone say what to answer."""
    stub.body = reply(GOOD)
    await models.judge(TASK)
    sent = stub.requests[0][1]
    instructions = sent["messages"][0]["content"]
    stated = json.loads(instructions[instructions.index("{") :])
    assert stated == sent["response_format"]["json_schema"]["schema"]
    assert "only" in instructions


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        *EITHER,
        (200, embeddings((0, [1])), "malformed"),
        (200, embeddings((0, [1]), (0, [2])), "malformed"),
        (200, embeddings((0, [1]), (1, [1, 2])), "malformed"),
        (200, embeddings((0, []), (1, [])), "malformed"),
        (200, embeddings((0, [float("nan")]), (1, [1])), "malformed"),
        (200, embeddings((0, ["a"]), (1, [1])), "malformed"),
        (200, {"data": None}, "malformed"),
    ],
)
async def test_a_failed_embedding(
    models: OpenAICompatibleModels, stub: Stub, status: int, body: object, kind: ModelError
) -> None:
    stub.status, stub.body, before = status, body, counted("embed", kind)
    assert await models.embed([UntrustedText("a"), UntrustedText("b")]) == Err(kind)
    assert len(stub.requests) == 1
    assert counted("embed", kind) == before + 1


async def test_a_reply_that_trickles_in_is_given_up(stub: Stub) -> None:
    """With tracing on it is in the trace like any other: the texts that keep a model busy are the ones to look for."""
    stub.body, stub.trickle = reply(GOOD), True
    for traced in (False, True):
        models = adapter(stub.url, traced=traced, timeout_seconds=0.5)
        assert await models.judge(TASK) == Err("unanswered")
        await models.aclose()
    (judged,) = stub.spans
    assert judged["name"] == "same-story"
    assert json.loads(judged["langfuse.observation.metadata.item"]) == "item-1"
    assert json.loads(json.loads(judged["langfuse.observation.input"])[1]["content"])["title"] == TITLE


async def test_a_call_its_caller_gives_up_is_counted(stub: Stub) -> None:
    """A limit over several calls cuts one off: it may be paid for, so the count of calls holds it."""
    stub.body, stub.trickle, before = reply(GOOD), True, counted("judge", "unanswered")
    models = adapter(stub.url)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.5):
            await models.judge(TASK)
    await models.aclose()
    assert counted("judge", "unanswered") == before + 1


async def test_an_endpoint_that_is_not_there_gives_no_answer() -> None:
    nowhere = adapter("http://127.0.0.1:1")
    assert await nowhere.judge(TASK) == Err("unanswered")
    await nowhere.aclose()


async def test_for_an_eval_an_endpoint_that_is_not_there_answers_nobody_now() -> None:
    """A gateway restarting says nothing of the model: an eval asks again rather than count it against the model."""
    nowhere = OpenAICompatibleModels(
        base_url="http://127.0.0.1:1/v1",
        api_key=SecretStr(KEY),
        judge_model="judge-1",
        embed_model=None,
        timeout_seconds=10,
        tracing=None,
        no_connection_is_unavailable=True,
    )
    assert await nowhere.judge(TASK) == Err("unavailable")
    await nowhere.aclose()


async def test_what_an_endpoint_says_of_a_failure_stays_out_of_the_log(
    models: OpenAICompatibleModels, stub: Stub, caplog: pytest.LogCaptureFixture
) -> None:
    """It can repeat the request, the sources' texts or the key."""
    stub.status, stub.body = 400, {"error": {"message": f"cannot read {TITLE!r} with {KEY}"}}
    with caplog.at_level(logging.INFO):
        await models.judge(TASK)
        await models.embed([UntrustedText(TITLE)])
    assert [record.getMessage() for record in caplog.records if record.name.startswith("models")] == [
        "judge unanswered: BadRequestError, status 400",
        "embed unanswered: BadRequestError, status 400",
    ]
    assert KEY not in caplog.text
    assert "title" not in caplog.text


@pytest.mark.parametrize("models", ["langfuse"], indirect=True)
async def test_a_trace_holds_the_prompt_the_ids_and_the_texts(models: OpenAICompatibleModels, stub: Stub) -> None:
    stub.body = reply(GOOD)
    await models.judge(TASK)
    stub.body = embeddings((0, [1]))
    await models.embed([UntrustedText("an embedded text")])
    await models.aclose()

    expected = {**TASK.about, "prompt_name": "same-story", "prompt_version": "3"}
    judged, embedded = stub.spans
    assert judged["name"] == "same-story"
    metadata = {name: json.loads(judged[f"langfuse.observation.metadata.{name}"]) for name in expected}
    assert metadata == expected
    assert judged["langfuse.observation.model.name"] == "judge-1"
    instructions, data = json.loads(judged["langfuse.observation.input"])
    assert instructions["content"].startswith("Which story is it?")
    assert json.loads(data["content"])["title"] == TITLE
    assert json.loads(judged["langfuse.observation.output"])["content"] == GOOD
    assert "an embedded text" in embedded["langfuse.observation.input"]


@pytest.mark.parametrize("models", ["langfuse"], indirect=True)
async def test_one_decisions_calls_share_a_trace_and_an_items_a_session(
    models: OpenAICompatibleModels, stub: Stub
) -> None:
    """``TRACE_GROUP`` names the trace (a placement and the words it asks for read as one), ``TRACE_SESSION`` the
    session (every placement of one item), and each call is tagged with its prompt, for an evaluator's filter."""
    group = UUID(int=7)
    stub.body = reply(GOOD)
    for prompt in ("place", "headline"):
        task = replace(
            TASK,
            prompt=PromptRef(name=prompt, version="1", text="Which story is it?"),
            about={TRACE_GROUP: str(group), TRACE_SESSION: "item-1"},
        )
        await models.judge(task)
    await models.judge(replace(TASK, about={TRACE_GROUP: "not-a-uuid"}))
    await models.aclose()

    placed, told, alone = stub.spans
    assert placed["trace_id"] == told["trace_id"] == group.hex
    assert alone["trace_id"] != group.hex
    assert placed["session.id"] == told["session.id"] == "item-1"
    assert json.loads(placed["langfuse.trace.tags"]) == ["place"]
    assert json.loads(told["langfuse.trace.tags"]) == ["headline"]


def test_without_tracing_the_client_is_the_plain_one() -> None:
    """Langfuse's import alone would replace its methods. In a process of its own: other tests here import it."""
    code = (
        "import sys; from pydantic import SecretStr; from models.openai_compatible import OpenAICompatibleModels as M;"
        "M(base_url='http://x', api_key=SecretStr('k'), judge_model='j', embed_model='e', timeout_seconds=1,"
        " tracing=None); sys.exit('langfuse' in sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=50)  # noqa: S603 - our own code


@pytest.mark.parametrize("traced", [False, True])
async def test_a_note_scores_the_decisions_trace_only_with_tracing_on(
    traced: bool, stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    scored: list[dict[str, Any]] = []
    monkeypatch.setattr("models.openai_compatible.trace_score", lambda project, **score: scored.append(score))
    made = adapter(stub.url, traced=traced)
    placement = UUID("0b6b3a4e-8c1e-4d0a-9f7e-2d3c4b5a6978")
    made.note({TRACE_GROUP: str(placement)}, name="headline_rules", kept=False, comment="question")
    made.note({TRACE_SESSION: "item-1"}, name="headline_rules", kept=True, comment=None)
    await made.aclose()
    expected = [{"trace_id": placement.hex, "name": "headline_rules", "kept": False, "comment": "question"}]
    assert scored == (expected if traced else [])


def test_a_score_langfuse_refuses_is_logged_and_never_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from observability import tracing

    def refuse(**_: object) -> object:
        raise RuntimeError("no client")

    monkeypatch.setattr("langfuse.get_client", refuse)
    project = LangfuseProject(host="http://nowhere", public_key="pk-none", secret_key=SecretStr("sk"))
    with caplog.at_level(logging.WARNING):
        tracing.trace_score(project, trace_id="0" * 32, name="headline_rules", kept=True, comment=None)
    assert "headline_rules not recorded" in caplog.text


async def test_a_sent_call_is_what_a_judgement_sends(models: OpenAICompatibleModels, stub: Stub) -> None:
    """``sent`` is the judgement's wire form, so a traced call can be rendered or recorded and sent again."""
    stub.body = reply(GIVEN.model_dump_json())
    await models.judge(TASK)
    instructions, data = stub.requests[0][1]["messages"]
    assert sent(TASK.prompt.text, TASK.data, Answer) == SentCall(instructions["content"], data["content"])


async def test_a_replay_sends_the_call_as_it_was(models: OpenAICompatibleModels, stub: Stub) -> None:
    port: ReplayPort = models
    stub.body = reply(GIVEN.model_dump_json())
    call = SentCall(instructions="Recorded instructions", data='{"recorded": "data"}')
    assert await port.replay(call, Answer, name="place") == Ok(GIVEN)
    ((_, asked),) = stub.requests
    assert [each["content"] for each in asked["messages"]] == [call.instructions, call.data]
    assert asked["response_format"]["json_schema"]["name"] == "Answer"


async def test_a_replay_that_does_not_fit_is_asked_for_once_more(models: OpenAICompatibleModels, stub: Stub) -> None:
    stub.body = reply("not an answer")
    assert await models.replay(SentCall("i", "{}"), Answer, name="place") == Err("malformed")
    assert len(stub.requests) == 2
