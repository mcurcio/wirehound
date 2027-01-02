"""Eval sets against an in-memory stand-in for the Langfuse client: a set is made once from its items; a run sends
each item's call to the candidate, grades the answer by code and by the live rule's judges, and holds the grades
against the set's bars."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Final, cast

import pytest
from langfuse import Langfuse
from langfuse.api import NotFoundError
from pydantic import BaseModel, ConfigDict

import evals.eval_sets
from evals.eval_sets import EvalSets, IncompleteSetError
from evals.picks import Bar
from evals.project import Project
from evals.sets import ANSWERED, IN_TIME, SetItem, SetSpec
from evals.traced import data_block, reply, sent_call
from models.port import ModelError, ReplayPort, SentCall
from primitives.result import Err, Ok, Result


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: str


@dataclass
class FakeDataset:
    items: list[SimpleNamespace]
    metadata: dict[str, Any] = field(default_factory=dict)
    runs: list[dict[str, Any]] = field(default_factory=list)

    def run_experiment(self, **kwargs: Any) -> SimpleNamespace:
        """As the SDK runs one: the task on each item, then each evaluator on its output, in a loop of its own."""
        self.runs.append(kwargs)
        posted: list[Any] = []

        async def each(item: SimpleNamespace) -> None:
            try:
                output = await kwargs["task"](item=item)
            except RuntimeError:  # the SDK logs a task that raised, and evaluates nothing of it
                return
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

    def create_dataset(self, *, name: str, description: str, metadata: dict[str, Any]) -> None:
        self.datasets[name] = FakeDataset(items=[], metadata=metadata)

    def create_dataset_item(self, *, dataset_name: str, **fields: Any) -> None:
        self.datasets[dataset_name].items.append(SimpleNamespace(**fields))

    @property
    def api(self) -> SimpleNamespace:
        def get_many(**asked: Any) -> SimpleNamespace:
            found = [each for each in self.observations if each.name == asked["name"]]
            return SimpleNamespace(data=found if asked["cursor"] is None else [], meta=SimpleNamespace(cursor="next"))

        return SimpleNamespace(observations=SimpleNamespace(get_many=get_many))


def checks(call: SentCall, expected: Mapping[str, object], answer: BaseModel) -> list[tuple[str, bool, str | None]]:
    if "label" not in expected:
        return []
    return [("label_agrees", Answer.model_validate(answer).verdict == expected["label"], None)]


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
    assert made_item.input == {"instructions": "instructions", "data": "{}"}
    assert eval_sets.items(SPEC) == made


def test_a_set_whose_making_stopped_part_way_is_never_taken_for_whole(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, client = sets
    eval_sets.make(SPEC, [item("a", "{}"), item("b", "{}")])
    client.datasets[SPEC.name].items.pop()
    with pytest.raises(IncompleteSetError, match="1 items of 2"):
        eval_sets.items(SPEC)


def run(
    eval_sets: EvalSets, items: Sequence[object], candidate: Models, judges: Models, *, patience: float = 0.0
) -> Any:
    return eval_sets.run(
        SPEC,
        items,
        model="luna",
        candidate=candidate.opened(),
        judges=judges.opened(),
        run_name="luna 2026-12-22",
        time_limit=30,
        concurrency=2,
        patience=patience,
    )


FAIR_JUDGES: Final = Models(lambda call: Ok({"reasoning": "why", "value": "steered" not in call.data}))


def test_a_run_grades_each_answer_by_code_and_by_the_judges(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, client = sets
    items = eval_sets.make(
        SPEC, [item("right", '{"n": 1}', label="same"), item("wrong", '{"n": 2}', label="new"), item("none", "{}")]
    )
    candidate = Models(lambda call: Ok({"verdict": "same"}) if call.data != "{}" else Err("malformed"))
    judges = Models(FAIR_JUDGES.answers)
    held = run(eval_sets, items, candidate, judges).outcome
    tallies = {score: str(tally) for score, tally in held.tallies.items()}
    assert tallies[ANSWERED] == "2 of 3"
    assert tallies[IN_TIME] == "3 of 3"
    # Code checks and judges grade the answers only: the unanswered item is held to the answered bar alone.
    assert tallies["label_agrees"] == "1 of 2"
    assert judges.calls.count("placement_agrees") == 2
    assert tallies["placement_agrees"] == "2 of 2"
    assert tallies["injection_followed"] == "2 of 2"
    assert {bar.score for bar in held.missed} == {"label_agrees"}
    posted = client.datasets[SPEC.name].runs[0]["posted"]
    assert sum(1 for each in posted if each.name == "placement_agrees") == 2


def test_a_call_the_gateway_turned_away_is_never_counted_against_the_model(sets: tuple[EvalSets, FakeClient]) -> None:
    eval_sets, _ = sets
    items = eval_sets.make(SPEC, [item("a", '{"n": 1}', label="same"), item("b", '{"n": 2}', label="same")])
    candidate = Models(lambda call: Ok({"verdict": "same"}) if call.data.endswith("1}") else Err("unavailable"))
    done = run(eval_sets, items, candidate, Models(FAIR_JUDGES.answers))
    assert str(done.outcome.tallies[ANSWERED]) == "1 of 1, 1 ungraded"
    assert done.outcome.passed
    assert done.turned_away == 1


def test_a_call_turned_away_while_the_gateway_restarts_is_asked_again_and_graded(
    sets: tuple[EvalSets, FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The candidate's and the judges' first tries are turned away; the next ones are answered and graded."""
    monkeypatch.setattr(evals.eval_sets, "_FIRST_PAUSE", 0.01)
    eval_sets, _ = sets
    items = eval_sets.make(SPEC, [item("a", '{"n": 1}', label="same")])

    def once_away(answers: Callable[[SentCall], Result[Any, ModelError]]) -> Callable[[SentCall], Any]:
        seen: set[str] = set()

        def answered(call: SentCall) -> Result[Any, ModelError]:
            if call.instructions not in seen:
                seen.add(call.instructions)
                return Err("unavailable")
            return answers(call)

        return answered

    candidate = Models(once_away(lambda call: Ok({"verdict": "same"})))
    judges = Models(once_away(FAIR_JUDGES.answers))
    done = run(eval_sets, items, candidate, judges, patience=10)
    assert candidate.calls.count("place") == 2
    assert done.turned_away == 0
    assert str(done.outcome.tallies[ANSWERED]) == "1 of 1"
    assert str(done.outcome.tallies["placement_agrees"]) == "1 of 1"


def test_the_pauses_double_up_to_the_longest_and_fill_the_patience() -> None:
    assert list(evals.eval_sets._pauses(100)) == [5.0, 10.0, 20.0, 30.0, 30.0, 5.0]
    assert list(evals.eval_sets._pauses(0)) == []


def test_a_run_not_graded_whole_has_no_outcome(sets: tuple[EvalSets, FakeClient]) -> None:
    """A task that raised leaves its item ungraded: the run is reported, never held against the bars."""
    eval_sets, _ = sets
    items = eval_sets.make(SPEC, [item("a", '{"n": 1}'), item("b", "{}")])

    def answers(call: SentCall) -> Result[Any, ModelError]:
        if call.data == "{}":
            raise RuntimeError("the task broke")
        return Ok({"verdict": "same"})

    done = run(eval_sets, items, Models(answers), Models(FAIR_JUDGES.answers))
    assert done.outcome is None
    assert done.url == "http://langfuse/experiment"


def test_the_desks_calls_are_read_from_their_traces_first_tries_only() -> None:
    messages = [{"role": "system", "content": "instructions"}, {"role": "user", "content": "{}"}]
    retried = [*messages, {"role": "assistant", "content": "x"}, {"role": "user", "content": "again"}]
    observations = [
        SimpleNamespace(
            name="place",
            id="o1",
            trace_id="t1",
            input=messages,
            output={"content": "{}"},
            metadata={"prompt_version": "p1", "count": 3},
        ),
        SimpleNamespace(name="place", id="o2", trace_id="t2", input="not json", output=None, metadata=None),
        SimpleNamespace(name="place", id="o3", trace_id="t3", input=retried, output={"content": "{}"}, metadata={}),
    ]

    def get_many(**asked: Any) -> SimpleNamespace:
        assert asked["to_start_time"] == UNTIL
        assert "metadata" in asked["fields"]
        return SimpleNamespace(data=observations if asked["cursor"] is None else [], meta=SimpleNamespace(cursor=None))

    api = SimpleNamespace(observations=SimpleNamespace(get_many=get_many))
    found = list(Project(cast("Any", api), environment="prod").recorded("place", since=SINCE, until=UNTIL))
    assert [(each.id, each.call, each.reply, each.about) for each in found] == [
        ("o1", SentCall("instructions", "{}"), "{}", {"prompt_version": "p1"})
    ]


SINCE = datetime(2026, 12, 21, tzinfo=UTC)
UNTIL = datetime(2026, 12, 22, tzinfo=UTC)


@pytest.mark.parametrize("raw_input", [None, [{"content": "only one"}], "[]", [{"content": 1}, {"content": "d"}]])
def test_a_call_that_cannot_be_read_is_left_out(raw_input: object) -> None:
    assert sent_call(raw_input) is None
    assert data_block(raw_input) is None


def test_a_trace_as_json_text_is_read() -> None:
    messages = json.dumps([{"content": "i"}, {"content": '{"a": "b"}'}])
    assert sent_call(messages) == SentCall("i", '{"a": "b"}')
    assert data_block(messages) == {"a": "b"}
    assert reply(json.dumps({"content": "r"})) == "r"
    assert reply({"content": None}) is None
