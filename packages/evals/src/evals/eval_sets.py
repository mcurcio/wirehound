"""Eval sets: Langfuse datasets of model calls, each sent again to candidate models as a Langfuse experiment, graded
by code and by the rubric's judges, and held against the set's bars (``evals.picks``).

An item is a call as it went over the wire (``models.port.SentCall``): one the desk made, taken from its trace, or one
rendered from a labelled case. Its expected output is what is known of the right answer: the label, or the answer the
live model gave (a reference, not a truth). A set is made once and then kept, so every run is graded on the same items;
a new prompt version needs a new set (the set's name holds it).

Every candidate's call is graded with:

- ``answered``: the reply read as the call's answer (one more try when it did not fit, as the desk asks it);
- ``in_time``: it came within the desk's time limit (the eval waits longer, so a slow model is still graded);
- the set's own code checks;
- each judge of the live rule for the call (``rubric.RULES``), on the candidate's answer.

A judge grades only the answered calls: its bar is a share of the answers, and ``answered`` holds the others to
their own bar. A code check grades each item it applies to, an unanswered one as failed."""

import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Any, Final, final

from langfuse import Evaluation, Langfuse
from langfuse.api import NotFoundError
from pydantic import BaseModel

from evals.judging import judged, rule_of
from evals.picks import Bar, Grade, Outcome, outcome
from models.port import ReplayPort, SentCall
from primitives.result import Err, Ok

ANSWERED: Final = "answered"
IN_TIME: Final = "in_time"
_PAGE: Final = 100


@final
@dataclass(frozen=True, slots=True)
class SetItem:
    """An item to add to a set: a stable id (re-adding one replaces it), the call, what is known of its answer, and
    where it came from (a traced call's ids, or none for a rendered case)."""

    id: str
    call: SentCall
    expected: Mapping[str, object]
    metadata: Mapping[str, str]
    source_trace_id: str | None = None
    source_observation_id: str | None = None


@final
@dataclass(frozen=True, slots=True)
class RecordedCall:
    """A call the desk made, as its trace holds it: the call, and the reply's text."""

    id: str
    trace_id: str
    call: SentCall
    reply: str


type Check = Callable[[SentCall, Mapping[str, object], BaseModel | None], Sequence[tuple[str, bool, str | None]]]
"""A set's code checks: the item's call, its expected output, and the candidate's answer (``None``: it gave none), to
each check that applies to the item: its name, whether it is kept, and a comment. With no answer each applicable check
is failed."""


@final
@dataclass(frozen=True, slots=True)
class SetSpec:
    """An eval set: its dataset's name, the call it holds (the prompt's name, as the live traces name it), what the
    answer is read as, its code checks and its bars."""

    name: str
    observation: str
    description: str
    answer: type[BaseModel]
    bars: tuple[Bar, ...]
    checks: Check = field(default=lambda _call, _expected, _answer: ())


type Opened = Callable[[], AbstractAsyncContextManager[ReplayPort]]
"""A candidate's or the judges' models, opened for one call: an experiment runs in an event loop of its own, which
an open client must not outlive."""


@final
@dataclass(frozen=True, slots=True)
class Run:
    """A model's run of a set: its outcome on the bars, and where Langfuse shows it."""

    outcome: Outcome
    url: str | None


@final
class IncompleteRunError(Exception):
    """An experiment ended with items left ungraded (its task or grading raised): its outcome would count too few."""


@final
class EvalSets:
    def __init__(self, client: Langfuse) -> None:
        """``client``: the project's, with tracing on, so each experiment's calls are traced in it. Its environment
        must not be the live one: the live rules would then judge the candidates' calls too."""
        self._client = client

    def items(self, spec: SetSpec) -> tuple[Any, ...] | None:
        """The set's items, or ``None`` when the set does not exist yet."""
        try:
            return tuple(self._client.get_dataset(spec.name).items)
        except NotFoundError:
            return None

    def make(self, spec: SetSpec, items: Iterable[SetItem]) -> tuple[Any, ...]:
        """Make the set with ``items`` and answer its items as Langfuse holds them. An item's id in Langfuse is prefixed
        with the set's (a hash of its name): Langfuse holds an item id once across all sets, and one case can be an
        item of two sets (another prompt version's)."""
        self._client.create_dataset(name=spec.name, description=spec.description)
        prefix = sha256(spec.name.encode()).hexdigest()[:12]
        for each in items:
            self._client.create_dataset_item(
                dataset_name=spec.name,
                id=f"{prefix}-{each.id}",
                input={"instructions": each.call.instructions, "data": each.call.data},
                expected_output=dict(each.expected),
                metadata={**each.metadata, "item": f"{prefix}-{each.id}"},
                source_trace_id=each.source_trace_id,
                source_observation_id=each.source_observation_id,
            )
        made = self.items(spec)
        assert made is not None  # noqa: S101 - it was just made
        return made

    def recorded(
        self, observation: str, *, environment: str, since: datetime, until: datetime
    ) -> Iterable[RecordedCall]:
        """Each call named ``observation`` traced in ``environment`` from ``since`` to ``until`` whose input and reply
        can be read."""
        cursor: str | None = None
        while True:
            page = self._client.api.observations.get_many(
                name=observation,
                environment=environment,
                from_start_time=since,
                to_start_time=until,
                fields="core,basic,io",
                limit=_PAGE,
                cursor=cursor,
            )
            for each in page.data:
                if (call := read_call(each.input, each.output)) is not None:
                    yield RecordedCall(id=each.id, trace_id=each.trace_id, call=call[0], reply=call[1])
            cursor = getattr(page.meta, "cursor", None)
            if not cursor or not page.data:
                return

    def run(
        self,
        spec: SetSpec,
        items: Sequence[object],
        *,
        model: str,
        candidate: Opened,
        judges: Opened,
        run_name: str,
        time_limit: float,
        concurrency: int,
    ) -> Run:
        """Send every item's call to ``model`` as one experiment named ``run_name``, grade each answer, and hold the
        grades against the set's bars."""
        grades: list[Grade] = []
        judges_of = rule_of(spec.observation).judges

        async def task(*, item: Any, **_: object) -> dict[str, object]:
            call = SentCall(instructions=item.input["instructions"], data=item.input["data"])
            started = time.monotonic()
            async with candidate() as models:
                replied = await models.replay(call, spec.answer, name=spec.observation)
            seconds = round(time.monotonic() - started, 1)
            match replied:
                case Ok(value=answer):
                    return {"answer": answer.model_dump(mode="json"), "failure": None, "seconds": seconds}
                case Err(error=error):
                    return {"answer": None, "failure": error, "seconds": seconds}

        async def grade(*, input: Any, output: Any, expected_output: Any, metadata: Any, **_: Any) -> list[Evaluation]:
            item_id = str(metadata["item"])
            seconds = float(output["seconds"])
            call = SentCall(instructions=input["instructions"], data=input["data"])
            answer = None if output["answer"] is None else spec.answer.model_validate(output["answer"])
            found: list[tuple[str, bool | None, str | None]] = [
                (IN_TIME, seconds <= time_limit, f"{seconds} s"),
                (ANSWERED, answer is not None, output["failure"]),
                *spec.checks(call, expected_output or {}, answer),
            ]
            if answer is not None:
                variables = {
                    "instructions": call.instructions,
                    "data": call.data,
                    "answer": json.dumps(output["answer"]),
                }
                async with judges() as models:
                    for judge in judges_of:
                        value, reasoning = await judged(models, judge, variables)
                        found.append((judge, value, reasoning))
            grades.extend(Grade(item=item_id, score=name, kept=kept) for name, kept, _ in found)
            return [
                Evaluation(name=name, value=kept, data_type="BOOLEAN", comment=comment)
                for name, kept, comment in found
                if kept is not None
            ]

        result = self._client.get_dataset(spec.name).run_experiment(
            name=spec.name,
            run_name=run_name,
            description=f"{spec.observation} calls sent to {model}",
            task=task,
            evaluators=[grade],
            max_concurrency=concurrency,
            metadata={"model": model},
        )
        if len({grade.item for grade in grades}) != len(items):
            raise IncompleteRunError(
                f"{spec.name}: {model} graded {len({g.item for g in grades})} of {len(items)} items"
            )
        return Run(outcome=outcome(model, grades, spec.bars), url=result.experiment_url)


def read_call(raw_input: object, raw_output: object) -> tuple[SentCall, str] | None:
    """A traced call's messages and reply, or ``None`` when either cannot be read: the input is the messages sent
    (``[0]`` the instructions, ``[1]`` the data block), the output the model's message."""
    try:
        messages: Any = json.loads(raw_input) if isinstance(raw_input, str) else raw_input
        output: Any = json.loads(raw_output) if isinstance(raw_output, str) else raw_output
        instructions, data, reply = messages[0]["content"], messages[1]["content"], output["content"]
    except (ValueError, TypeError, LookupError):
        return None
    if not all(isinstance(each, str) for each in (instructions, data, reply)):
        return None
    return SentCall(instructions=instructions, data=data), reply
