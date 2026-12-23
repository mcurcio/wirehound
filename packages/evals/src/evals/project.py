"""The install's Langfuse project: setup writes ``rubric`` into it, check scores ``headline_rules`` on new calls.

Setup's steps, in order, each reported ``ok`` (nothing to do), ``changed``, ``duplicate`` (a name matches more than one
object: none touched) or ``skipped`` (a step it rests on did not end ok or changed):

- ``connection``: the LLM connection (``rubric.CONNECTION_PROVIDER``), upserted every time, since Langfuse never
  returns the stored key, so it cannot be compared;
- ``score_configs``: created when absent, updated when the description or bounds differ;
- ``queue``: the owner's review queue, created when absent. The API cannot change a queue, so one that lacks a score
  this version grades with is kept, and the outcome's note names the scores to add in Langfuse's UI;
- ``judges``: created when absent, updated when prompt, model, mapping or output differ. Langfuse checks the model
  with a live call on each write, so an unchanged judge is never rewritten. A judge Langfuse paused (billing,
  authentication, connectivity) fails the step with ``JudgePaused``; only its UI resumes one;
- ``rules``: created when absent, updated when a compared field differs.
"""

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from random import Random
from typing import Any, Final, Literal, Protocol, final

from langfuse.api import AnnotationQueueObjectType, CreateScoreRequest, ScoreDataType

from evals.headline_rules import check, headline_of, sources_of
from evals.reconcile import Decision, Existing, decide, json_read_back
from evals.review import READ_SCORES, JudgeScore, judged_calls, pick
from evals.rubric import (
    HEADLINE_RULES,
    JUDGE_TYPE,
    JUDGES,
    QUEUE_DESCRIPTION,
    QUEUE_NAME,
    QUEUE_SCORES,
    RULES,
    SCORE_CONFIGS,
    connection_fields,
    evaluator_fields,
    paused_reason,
    rule_fields,
)
from evals.sets import RecordedCall
from evals.traced import cursors, data_block, metadata, reply, sent_call

type StepStatus = Literal["ok", "changed", "duplicate", "skipped"]

_PAGE: Final = 100
_HEADLINE: Final = "headline"


class JudgePausedError(Exception):
    """A judge Langfuse paused: its reason codes. Only Langfuse's UI resumes it."""


@final
@dataclass(frozen=True, slots=True)
class StepOutcome:
    step: str
    status: StepStatus
    note: str | None = None
    """What the owner has to do by hand, when anything."""


@final
@dataclass(frozen=True, slots=True)
class CheckReport:
    """``evals-check``: headlines scored, of them those that broke a rule, and calls with no headline to read."""

    scored: int
    broken: int
    unreadable: int


@final
@dataclass(frozen=True, slots=True)
class QueueReport:
    """``evals-queue``: calls judged in the window, of them those a judge failed, and the calls added to the queue."""

    judged: int
    failed: int
    added: int


class QueueMissingError(Exception):
    """The owner's review queue is not in the project (or is there twice): run ``evals-setup``."""


class LangfuseApi(Protocol):
    """The parts of ``langfuse.Langfuse().api`` this module uses (SDK 5.3.0)."""

    @property
    def llm_connections(self) -> Any: ...
    @property
    def score_configs(self) -> Any: ...
    @property
    def annotation_queues(self) -> Any: ...
    @property
    def evaluators(self) -> Any: ...
    @property
    def evaluation_rules(self) -> Any: ...
    @property
    def observations(self) -> Any: ...
    @property
    def scores(self) -> Any: ...


@final
class Project:
    def __init__(self, api: LangfuseApi, *, environment: str) -> None:
        """``environment``: the one the live calls are traced under, which the rules and scores name."""
        self._api = api
        self._environment = environment
        self._score_config_ids: dict[str, str] = {}
        self._notes: dict[str, str] = {}
        self._judge_ids: dict[str, str] = {}

    # --- setup ----------------------------------------------------------------------------------------------------

    def setup(
        self, *, judge_model: str, llm_base_url: str, llm_key: Callable[[], str], sampling: float
    ) -> tuple[StepOutcome, ...]:
        """Every step in order; a step whose prerequisite did not end ok or changed is skipped.

        Raises:
            JudgePausedError: after every judge is written, when Langfuse holds one paused."""
        outcomes: dict[str, StepStatus] = {}
        self._notes = {}

        def run(step: str, needs: tuple[str, ...], do: Callable[[], StepStatus]) -> None:
            unmet = any(outcomes.get(before) not in ("ok", "changed") for before in needs)
            outcomes[step] = "skipped" if unmet else do()

        run("connection", (), lambda: self._connection(llm_base_url, judge_model, llm_key))
        run("score_configs", (), self._score_configs)
        run("queue", ("score_configs",), self._queue)
        run("judges", ("connection", "score_configs"), lambda: self._judges(judge_model))
        run("rules", ("judges",), lambda: self._rules(sampling))
        return tuple(StepOutcome(step, status, self._notes.get(step)) for step, status in outcomes.items())

    def _connection(self, base_url: str, model: str, key: Callable[[], str]) -> StepStatus:
        self._api.llm_connections.upsert(**connection_fields(base_url=base_url, model=model), secret_key=key())
        return "changed"

    def _score_configs(self) -> StepStatus:
        configs = list(_pages(lambda page: self._api.score_configs.get(page=page, limit=_PAGE)))
        decisions = []
        for spec in SCORE_CONFIGS:
            found = [
                Existing(
                    id=str(c.id),
                    fields={"description": c.description, "min_value": c.min_value, "max_value": c.max_value},
                )
                for c in configs
                if c.name == spec.name and not getattr(c, "is_archived", False)
            ]
            decisions.append((spec, decide(spec.fields(), found, compared=frozenset(spec.fields()))))
        if any(d.verb == "duplicate" for _, d in decisions):
            return "duplicate"
        status: StepStatus = "ok"
        for spec, decision in decisions:
            if decision.verb == "create":
                created = self._api.score_configs.create(
                    name=spec.name, data_type=spec.data_type, **_set(spec.fields())
                )
                self._score_config_ids[spec.name] = str(created.id)
                status = "changed"
            else:
                if decision.verb == "update":
                    self._api.score_configs.update(_held(decision), **_set(spec.fields()))
                    status = "changed"
                self._score_config_ids[spec.name] = _held(decision)
        return status

    def _queue(self) -> StepStatus:
        queues = list(_pages(lambda page: self._api.annotation_queues.list_queues(page=page, limit=_PAGE)))
        decision = decide({}, [Existing(str(q.id), {}) for q in queues if q.name == QUEUE_NAME], compared=frozenset())
        if decision.verb == "duplicate":
            return "duplicate"
        if decision.verb == "keep":
            (held,) = [q for q in queues if q.name == QUEUE_NAME]
            graded = {str(config_id) for config_id in (getattr(held, "score_config_ids", None) or ())}
            missing = sorted(name for name in QUEUE_SCORES if self._score_config_ids[name] not in graded)
            if missing:
                self._notes["queue"] = f"add the scores {', '.join(missing)} to {QUEUE_NAME!r} in Langfuse"
            return "ok"
        self._api.annotation_queues.create_queue(
            name=QUEUE_NAME,
            description=QUEUE_DESCRIPTION,
            score_config_ids=[self._score_config_ids[name] for name in QUEUE_SCORES],
        )
        return "changed"

    def _judges(self, model: str) -> StepStatus:
        held = [_wire(e) for e in cursors(lambda cursor: self._api.evaluators.list(limit=_PAGE, cursor=cursor))]
        decisions = []
        for spec in JUDGES:
            desired = evaluator_fields(spec, model=model)
            found = [
                Existing(str(e["id"]), e) for e in held if e.get("name") == spec.name and e.get("type") == JUDGE_TYPE
            ]
            decisions.append((spec, desired, decide(desired, found, compared=frozenset(desired))))
        if any(d.verb == "duplicate" for _, _, d in decisions):
            return "duplicate"
        status: StepStatus = "ok"
        paused: list[str] = []
        by_id = {str(e["id"]): e for e in held}
        for spec, desired, decision in decisions:
            request = {"type": JUDGE_TYPE, **desired}
            if decision.verb == "create":
                now = _wire(self._api.evaluators.create(request={"name": spec.name, **request}))
                status = "changed"
            elif decision.verb == "update":
                now = _wire(self._api.evaluators.update(_held(decision), request=request))
                status = "changed"
            else:
                now = by_id[_held(decision)]
            self._judge_ids[spec.name] = str(now["id"])
            if (reason := paused_reason(now)) is not None:
                paused.append(f"{spec.name}:{reason}")
        if paused:
            raise JudgePausedError(",".join(sorted(paused)))
        return status

    def _rules(self, sampling: float) -> StepStatus:
        held = [_wire(r) for r in cursors(lambda cursor: self._api.evaluation_rules.list(limit=_PAGE, cursor=cursor))]
        decisions = []
        for spec in RULES:
            desired = rule_fields(spec, judge_ids=self._judge_ids, environment=self._environment, sampling=sampling)
            found = [Existing(str(r["id"]), _comparable(r)) for r in held if r.get("name") == spec.name]
            decisions.append((spec, desired, decide(_comparable(desired), found, compared=frozenset(desired))))
        if any(d.verb == "duplicate" for _, _, d in decisions):
            return "duplicate"
        status: StepStatus = "ok"
        for spec, desired, decision in decisions:
            fields = {
                "enabled": desired["enabled"],
                "sampling": desired["sampling"],
                "filter": desired["filter"],
                "evaluator_assignments": desired["evaluatorAssignments"],
            }
            if decision.verb == "create":
                self._api.evaluation_rules.create(name=spec.name, **fields)
                status = "changed"
            elif decision.verb == "update":
                self._api.evaluation_rules.update(_held(decision), **fields)
                status = "changed"
        return status

    # --- queue ----------------------------------------------------------------------------------------------------

    def fill_queue(self, *, since: datetime, size: int, rng: Random) -> QueueReport:
        """Add up to ``size`` calls judged since ``since`` to the owner's review queue, failed ones first
        (``evals.review``). A call the queue already holds, graded or not, is never added again.

        Raises:
            QueueMissingError: no queue named ``rubric.QUEUE_NAME``, or more than one."""
        queues = [
            q
            for q in _pages(lambda page: self._api.annotation_queues.list_queues(page=page, limit=_PAGE))
            if q.name == QUEUE_NAME
        ]
        if len(queues) != 1:
            raise QueueMissingError(f"{len(queues)} queues are named {QUEUE_NAME!r}")
        queue_id = str(queues[0].id)
        held = frozenset(
            str(item.object_id)
            for item in _pages(
                lambda page: self._api.annotation_queues.list_queue_items(queue_id, page=page, limit=_PAGE)
            )
        )
        calls = judged_calls(self._judge_scores(since))
        chosen = pick(calls, held=held, size=size, rng=rng)
        for call in chosen:
            self._api.annotation_queues.create_queue_item(
                queue_id, object_id=call.observation_id, object_type=AnnotationQueueObjectType.OBSERVATION
            )
        return QueueReport(judged=len(calls), failed=sum(1 for c in calls if c.failed), added=len(chosen))

    def _judge_scores(self, since: datetime) -> Iterator[JudgeScore]:
        """The read judges' boolean scores on calls since ``since``; a score on a whole trace has no call, so none."""
        for score in cursors(
            lambda cursor: self._api.scores.get_many(
                fields="subject",
                name=",".join(sorted(READ_SCORES)),
                source="EVAL",
                data_type="BOOLEAN",
                environment=self._environment,
                from_timestamp=since,
                limit=_PAGE,
                cursor=cursor,
            )
        ):
            subject = getattr(score, "subject", None)
            observation = getattr(subject, "id", None) if getattr(subject, "kind", None) == "observation" else None
            if score.name in READ_SCORES and isinstance(observation, str) and isinstance(score.value, bool):
                yield JudgeScore(observation_id=observation, name=score.name, value=score.value)

    # --- check ----------------------------------------------------------------------------------------------------

    def data_blocks(self, observation: str, *, since: datetime) -> Iterator[dict[str, Any]]:
        """The data block of each call named ``observation`` traced since ``since`` in the live environment, as the
        call sent it; a call whose input cannot be read is left out."""
        for each in self._calls(observation, since):
            if (data := data_block(each.input)) is not None:
                yield data

    def recorded(self, observation: str, *, since: datetime, until: datetime) -> Iterator[RecordedCall]:
        """Each call named ``observation`` traced from ``since`` to ``until`` in the live environment whose input and
        reply can be read, with the prompt and version it names. The models adapter traces a call's second try under
        the same name: only an observation's first sending is taken, the one whose call is not a retry (two
        messages)."""
        for each in self._calls(observation, since, until):
            call, text = sent_call(each.input), reply(each.output)
            if call is None or text is None or _messages(each.input) != 2:
                continue
            held = metadata(getattr(each, "metadata", None))
            yield RecordedCall(
                id=each.id,
                trace_id=each.trace_id,
                call=call,
                reply=text,
                about={key: value for key, value in held.items() if isinstance(value, str)},
            )

    def _calls(self, observation: str, since: datetime, until: datetime | None = None) -> Iterator[Any]:
        """Each call named ``observation`` traced since ``since`` (and before ``until``) in the live environment, with
        its input, output and metadata."""
        return cursors(
            lambda cursor: self._api.observations.get_many(
                name=observation,
                environment=self._environment,
                from_start_time=since,
                to_start_time=until,
                fields="core,basic,io,metadata",
                limit=_PAGE,
                cursor=cursor,
            )
        )

    def check_headlines(self, *, since: datetime) -> CheckReport:
        """Score ``headline_rules`` on every ``headline`` call traced since ``since``. A score's id is derived from its
        call's, so checking a call again replaces its score rather than adding one."""
        scored = broken = unreadable = 0
        for observation in self._calls(_HEADLINE, since):
            read = _headline_call(observation.input, observation.output)
            if read is None:
                unreadable += 1
                continue
            headline, sources = read
            checked = check(headline, sources)
            self._api.scores.create(
                request=[
                    CreateScoreRequest(
                        id=f"{HEADLINE_RULES}-{observation.id}",
                        trace_id=observation.trace_id,
                        observation_id=observation.id,
                        name=HEADLINE_RULES,
                        value=1 if checked.kept else 0,
                        data_type=ScoreDataType("BOOLEAN"),
                        comment=", ".join(checked.broken) or None,
                        environment=self._environment,
                    )
                ]
            )
            scored += 1
            broken += 0 if checked.kept else 1
        return CheckReport(scored=scored, broken=broken, unreadable=unreadable)


def _messages(raw_input: object) -> int:
    try:
        messages: Any = json.loads(raw_input) if isinstance(raw_input, str) else raw_input
        return len(messages)
    except (ValueError, TypeError):
        return 0


def _headline_call(raw_input: object, raw_output: object) -> tuple[str, str] | None:
    """The headline a call answered and the sources it was written from, or ``None`` when either cannot be read."""
    data, content = data_block(raw_input), reply(raw_output)
    if data is None or content is None:
        return None
    headline = headline_of(content)
    return None if headline is None else (headline, sources_of(data))


def _held(decision: Decision) -> str:
    """The id of the object an ``update`` or ``keep`` names (``decide`` sets it for both)."""
    if decision.existing_id is None:
        raise ValueError(f"a {decision.verb} names no object")
    return decision.existing_id


def _object(value: object) -> dict[str, Any]:
    read = json_read_back(value)
    if not isinstance(read, dict):
        raise TypeError("Langfuse answered something other than an object")
    return read


def _set(fields: Mapping[str, object]) -> dict[str, object]:
    return {name: value for name, value in fields.items() if value is not None}


def _wire(model: Any) -> dict[str, Any]:
    """An SDK model as the API's JSON (camelCase keys), as setup compares it."""
    dumped = model if isinstance(model, dict) else model.dict(by_alias=True)
    return _object(json.loads(json.dumps(dumped, default=str)))


def _comparable(fields: Mapping[str, object]) -> dict[str, object]:
    """A rule's fields with list order ignored: Langfuse returns filters and assignments in its own order."""
    read = _object(dict(fields))
    for key in ("filter", "evaluatorAssignments"):
        rows = read.get(key)
        if isinstance(rows, list):
            read[key] = _sorted(
                [
                    {**row, "variableMapping": _sorted(row.get("variableMapping"))}
                    if isinstance(row, dict) and "variableMapping" in row
                    else row
                    for row in rows
                ]
            )
    return read


def _sorted(rows: object) -> object:
    if not isinstance(rows, list):
        return rows
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))


def _pages(fetch: Callable[[int], Any]) -> Iterator[Any]:
    page = 1
    while True:
        response = fetch(page)
        yield from response.data
        if page >= response.meta.total_pages:
            return
        page += 1


__all__: Sequence[str] = (
    "CheckReport",
    "JudgePausedError",
    "LangfuseApi",
    "Project",
    "QueueMissingError",
    "QueueReport",
    "StepOutcome",
)
