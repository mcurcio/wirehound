"""Eval sets kept in Langfuse: a dataset of model calls (``evals.sets``), each sent again to a candidate model as a
Langfuse experiment, graded by code and by the rubric's judges, and held against the set's bars (``evals.picks``).

An item is a call as it went over the wire (``models.port.SentCall``): one the desk made, taken from its trace, or one
rendered from a labelled case. Its expected output is what is known of the right answer: the label, or the answer the
live model gave (a reference, not a truth). A set is made once and then kept, so every run is graded on the same items.

Each candidate's call is graded with:

- ``answered``: the reply read as the call's answer (one more try when it did not fit, as the desk asks it);
- ``in_time``: it came within the desk's time limit (the eval waits longer, so a slow model is still graded);
- the set's code checks, and each judge of the live rule for the call (``rubric.RULES``): only on an answer, so their
  bars are shares of the answers, and ``answered`` holds the unanswered to theirs.

A call the gateway turned away (``unavailable``: a limit reached, out of service) says nothing of the model: it is
left ungraded and reported, never counted against it.

The SDK traces each experiment's calls in its own environment, ``sdk-experiment``, whatever the client's: no live
judge rule (filtered on the live environment) grades them."""

import json
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Final, final

from langfuse import Evaluation, Langfuse
from langfuse.api import NotFoundError

from evals.judging import judged, rule_of
from evals.picks import Grade, Outcome, outcome
from evals.sets import ANSWERED, IN_TIME, SetItem, SetSpec
from models.port import ReplayPort, SentCall
from primitives.result import Err, Ok

EXPERIMENT_ENVIRONMENT: Final = "sdk-experiment"
"""Where the SDK traces an experiment's calls (``langfuse._client.constants``): never a live environment."""
_SIZE: Final = "items"
"""The dataset's metadata key that holds how many items it was made with."""

type Opened = Callable[[], AbstractAsyncContextManager[ReplayPort]]
"""A candidate's or the judges' models, opened for one call: an experiment runs in an event loop of its own, which an
open client must not outlive."""


@final
class IncompleteSetError(Exception):
    """A set holds fewer items than it was made with (its making stopped part way): delete it in Langfuse."""


@final
@dataclass(frozen=True, slots=True)
class Run:
    """A model's run of a set: its outcome on the bars (``None`` when some items were not graded: the task or a grade
    raised), the items the gateway turned away, and where Langfuse shows it."""

    model: str
    outcome: Outcome | None
    turned_away: int
    url: str | None


@final
class EvalSets:
    def __init__(self, client: Langfuse) -> None:
        """``client``: the project's, with tracing on, so each experiment's calls are traced in it."""
        self._client = client

    def items(self, spec: SetSpec) -> tuple[Any, ...] | None:
        """The set's items, or ``None`` when it does not exist yet. Raises :class:`IncompleteSetError`."""
        try:
            dataset = self._client.get_dataset(spec.name)
        except NotFoundError:
            return None
        items = tuple(dataset.items)
        made = (dataset.metadata or {}).get(_SIZE) if isinstance(dataset.metadata, dict) else None
        if made != len(items):
            raise IncompleteSetError(f"{spec.name} holds {len(items)} items of {made}: delete it in Langfuse")
        return items

    def make(self, spec: SetSpec, items: Sequence[SetItem]) -> tuple[Any, ...]:
        """Make the set with ``items`` and answer them as Langfuse holds them. An item's id in Langfuse is prefixed
        with a hash of the set's name: Langfuse holds an item id once across all sets, and one case can be an item of
        two sets (another prompt version's). The set records how many items it was made with, so one whose making
        stopped part way is never taken for whole."""
        self._client.create_dataset(name=spec.name, description=spec.description, metadata={_SIZE: len(items)})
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
        graded: set[str] = set()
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
            item = str(metadata["item"])
            found = await _graded(spec, judges, judges_of, input, output, expected_output or {}, time_limit)
            grades.extend(Grade(item=item, score=name, kept=kept) for name, kept, _ in found)
            graded.add(item)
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
        turned_away = sum(1 for each in grades if each.score == ANSWERED and each.kept is None)
        whole = len(graded) == len(items)
        return Run(
            model=model,
            outcome=outcome(model, grades, spec.bars) if whole else None,
            turned_away=turned_away,
            url=result.experiment_url,
        )


async def _graded(
    spec: SetSpec,
    judges: Opened,
    judges_of: Iterable[str],
    item_input: Any,
    output: Any,
    expected: Any,
    time_limit: float,
) -> list[tuple[str, bool | None, str | None]]:
    """One item's grades: ``answered`` and ``in_time``; on an answer, the set's checks and the judges. A call the
    gateway turned away is ungraded (``None``) on both."""
    seconds = float(output["seconds"])
    if output["failure"] == "unavailable":
        return [(ANSWERED, None, "the gateway turned the call away"), (IN_TIME, None, None)]
    found: list[tuple[str, bool | None, str | None]] = [
        (ANSWERED, output["answer"] is not None, output["failure"]),
        (IN_TIME, seconds <= time_limit, f"{seconds} s"),
    ]
    if output["answer"] is None:
        return found
    answer = spec.answer.model_validate(output["answer"])
    call = SentCall(instructions=item_input["instructions"], data=item_input["data"])
    found += spec.checks(call, expected, answer)
    variables = {"instructions": call.instructions, "data": call.data, "answer": json.dumps(output["answer"])}
    async with judges() as models:
        for judge in judges_of:
            value, reasoning = await judged(models, judge, variables)
            found.append((judge, value, reasoning))
    return found
