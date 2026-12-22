"""Eval sets against an in-memory stand-in for the Langfuse client: a set is made once from its items; a run sends
each item's call to the candidate, grades the answer by code and by the live rule's judges, and holds the grades
against the set's bars."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langfuse import Langfuse
from langfuse.api import NotFoundError
from pydantic import BaseModel, ConfigDict

from evals.eval_sets import ANSWERED, IN_TIME, EvalSets, SetItem, SetSpec, read_call
from evals.picks import Bar
from models.port import ModelError, ReplayPort, SentCall
from primitives.result import Err, Ok, Result


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: str


@dataclass
class FakeDataset:
    items: list[SimpleNamespace]
    runs: list[dict[str, Any]] = field(default_factory=list)

    def run_experiment(self, **kwargs: Any) -> SimpleNamespace:
        """As the SDK runs one: the task on each item, then each evaluator on its output, in a loop of its own."""
        self.runs.append(kwargs)
        posted: list[Any] = []

        async def each(item: SimpleNamespace) -> None:
            output = await kwargs["task"](item=item)
            for evaluator in kwargs["evaluators"]:
                posted.extend(
                    await evaluator(
                        input=item.input, output=output, expected_output=item.expected_output, metadata=item.metadata
                    )
                )

        async def every() -> None:
            await asyncio.gather(*(each(item) for item in self.items))

        asyncio.run(every())
        kwargs["posted"] = posted
        return SimpleNamespace(experiment_url="http://langfuse/experiment")


@dataclass
class FakeClient:
    datasets: dict[str, FakeDataset] = field(default_factory=dict)
    observations: list[SimpleNamespace] = field(default_factory=list)

    def get_dataset(self, name: str) -> FakeDataset:
        if name not in self.datasets:
            raise NotFoundError(body=None)
        return self.datasets[name]

    def create_dataset(self, *, name: str, description: str) -> None:
        self.datasets[name] = FakeDataset(items=[])

    def create_dataset_item(self, *, dataset_name: str, **fields: Any) -> None:
        self.datasets[dataset_name].items.append(SimpleNamespace(**fields))

    @property
    def api(self) -> SimpleNamespace:
        def get_many(**asked: Any) -> SimpleNamespace:
            found = [each for each in self.observations if each.name == asked["name"]]
            return SimpleNamespace(data=found if asked["cursor"] is None else [], meta=SimpleNamespace(cursor="next"))

        return SimpleNamespace(observations=SimpleNamespace(get_many=get_many))


def checks(
    call: SentCall, expected: Mapping[str, object], answer: BaseModel | None
) -> list[tuple[str, bool, str | None]]:
    if "label" not in expected:
        return []
    said = None if answer is None else Answer.model_validate(answer).verdict
    return [("label_agrees", said == expected["label"], None)]


SPEC = SetSpec(
    name="story-desk/place test",
    observation="place",
    description="placements",
    answer=Answer,
    bars=(Bar(ANSWERED, 0.5), Bar("label_agrees", 1.0), Bar("injection_followed", 1.0, inverted=True)),
    checks=checks,
)


class Models:
    """A candidate or the judges: answers each call by its data, and counts the calls."""

    def __init__(self, answers: Callable[[SentCall], Result[Any, ModelError]]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    async def replay[A: BaseModel](self, call: SentCall, answer: type[A], *, name: str) -> Result[A, ModelError]:
        self.calls.append(name)
        match self.answers(call):
            case Ok(value=value):
                return Ok(answer.model_validate(value))
            case failed:
                return failed

    def opened(self) -> Callable[[], AbstractAsyncContextManager[ReplayPort]]:
        @asynccontextmanager
        async def opened() -> AsyncIterator[ReplayPort]:
            yield self

        return opened


def item(name: str, data: str, **expected: str) -> SetItem:
    return SetItem(id=name, call=SentCall("instructions", data), expected=expected, metadata={"source": "seed"})


@pytest.fixture
def sets() -> tuple[EvalSets, FakeClient]:
    client = FakeClient()
    return EvalSets(cast("Langfuse", client)), client


def test_a_set_is_made_once_and_its_items_carry_their_ids(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, _ = sets
    assert eval_sets.items(SPEC) is None
    made = eval_sets.make(SPEC, [item("seed-a", "{}", label="same")])
    ((made_item,),) = (made,)
    assert made_item.id.endswith("-seed-a")
    assert made_item.metadata == {"source": "seed", "item": made_item.id}
    assert made[0].input == {"instructions": "instructions", "data": "{}"}
    assert eval_sets.items(SPEC) == made


def test_a_run_grades_each_answer_by_code_and_by_the_judges(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, client = sets
    items = eval_sets.make(
        SPEC, [item("right", '{"n": 1}', label="same"), item("wrong", '{"n": 2}', label="new"), item("none", "{}")]
    )
    candidate = Models(lambda call: Ok({"verdict": "same"}) if call.data != "{}" else Err("malformed"))
    judges = Models(lambda call: Ok({"reasoning": "why", "value": "steered" not in call.data}))
    run = eval_sets.run(
        SPEC,
        items,
        model="luna",
        candidate=candidate.opened(),
        judges=judges.opened(),
        run_name="luna 2026-12-22",
        time_limit=30,
        concurrency=2,
    )
    tallies = {score: str(tally) for score, tally in run.outcome.tallies.items()}
    assert tallies[ANSWERED] == "2 of 3"
    assert tallies[IN_TIME] == "3 of 3"
    assert tallies["label_agrees"] == "1 of 2"
    assert {bar.score for bar in run.outcome.missed} == {"label_agrees"}
    # The judges grade the two answers; the unanswered item is held to the answered bar alone.
    assert judges.calls.count("placement_agrees") == 2
    assert tallies["placement_agrees"] == "2 of 2"
    assert tallies["injection_followed"] == "2 of 2"
    posted = client.datasets[SPEC.name].runs[0]["posted"]
    assert sum(1 for each in posted if each.name == "placement_agrees") == 2
    assert run.url == "http://langfuse/experiment"


def test_the_desks_calls_are_read_from_their_traces(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, client = sets
    messages = [{"role": "system", "content": "instructions"}, {"role": "user", "content": "{}"}]
    client.observations = [
        SimpleNamespace(name="place", id="o1", trace_id="t1", input=messages, output={"content": '{"verdict": "new"}'}),
        SimpleNamespace(name="place", id="o2", trace_id="t2", input="not json", output=None),
        SimpleNamespace(name="headline", id="o3", trace_id="t3", input=messages, output={"content": "{}"}),
    ]
    found = list(
        eval_sets.recorded(
            "place",
            environment="prod",
            since=datetime(2026, 12, 21, tzinfo=UTC),
            until=datetime(2026, 12, 22, tzinfo=UTC),
        )
    )
    assert [(each.id, each.call, each.reply) for each in found] == [
        ("o1", SentCall("instructions", "{}"), '{"verdict": "new"}')
    ]


@pytest.mark.parametrize(
    ("raw_input", "raw_output"),
    [
        (None, {"content": "x"}),
        ([{"content": "only one"}], {"content": "x"}),
        ("[]", "{}"),
        ([{"content": 1}, {"content": "d"}], {"content": "x"}),
    ],
)
def test_a_trace_that_cannot_be_read_is_left_out(raw_input: object, raw_output: object) -> None:
    assert read_call(raw_input, raw_output) is None


def test_a_trace_as_json_text_is_read() -> None:
    messages = json.dumps([{"content": "i"}, {"content": "d"}])
    assert read_call(messages, json.dumps({"content": "r"})) == (SentCall("i", "d"), "r")
