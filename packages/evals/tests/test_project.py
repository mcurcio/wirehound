"""Setup and check against an in-memory stand-in for Langfuse's public API (the SDK's calls, as the adapter makes
them): setup writes the rubric once and then finds nothing to do; check scores each headline once."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from random import Random
from types import SimpleNamespace
from typing import Any

import pytest

from evals.project import JudgePausedError, Project, QueueMissingError
from evals.rubric import HEADLINE_RULES, JUDGES, QUEUE_NAME, RULES, SCORE_CONFIGS

SINCE = datetime(2026, 12, 20, tzinfo=UTC)


def _page(data: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(data=data, meta=SimpleNamespace(total_pages=1, cursor=None))


@dataclass
class FakeApi:
    connections: list[dict[str, Any]] = field(default_factory=list)
    configs: list[SimpleNamespace] = field(default_factory=list)
    queues: list[SimpleNamespace] = field(default_factory=list)
    judges: list[dict[str, Any]] = field(default_factory=list)
    rules: list[dict[str, Any]] = field(default_factory=list)
    calls: list[SimpleNamespace] = field(default_factory=list)
    scores: dict[str, Any] = field(default_factory=dict)
    judged: list[SimpleNamespace] = field(default_factory=list)
    items: list[SimpleNamespace] = field(default_factory=list)
    score_queries: list[dict[str, Any]] = field(default_factory=list)
    writes: int = 0
    paused: bool = False

    def __post_init__(self) -> None:
        self.llm_connections = SimpleNamespace(upsert=lambda **kw: self.connections.append(kw))
        self.score_configs = SimpleNamespace(
            get=lambda page, limit: _page(self.configs), create=self._config, update=self._update_config
        )
        self.annotation_queues = SimpleNamespace(
            list_queues=lambda page, limit: _page(self.queues),
            create_queue=self._queue,
            list_queue_items=lambda queue_id, page, limit: _page(self.items),
            create_queue_item=self._item,
        )
        self.evaluators = SimpleNamespace(
            list=lambda limit, cursor: _page(self.judges), create=self._judge, update=self._update_judge
        )
        self.evaluation_rules = SimpleNamespace(
            list=lambda limit, cursor: _page(self.rules), create=self._rule, update=self._update_rule
        )
        self.observations = SimpleNamespace(get_many=lambda **kw: _page(self.calls))
        self.scores = SimpleNamespace(create=self._score, get_many=self._scores)  # type: ignore[assignment]
        self.written: dict[str, Any] = {}

    def _config(self, *, name: str, data_type: str, **fields: Any) -> SimpleNamespace:
        self.writes += 1
        made = SimpleNamespace(
            id=f"config-{name}",
            name=name,
            data_type=data_type,
            description=fields.get("description"),
            min_value=fields.get("min_value"),
            max_value=fields.get("max_value"),
        )
        self.configs.append(made)
        return made

    def _update_config(self, config_id: str, **fields: Any) -> None:
        self.writes += 1

    def _queue(self, **fields: Any) -> None:
        self.writes += 1
        self.queues.append(SimpleNamespace(id="queue-1", **fields))

    def _judge(self, *, request: dict[str, Any]) -> dict[str, Any]:
        self.writes += 1
        made = {**request, "id": f"judge-{request['name']}", "status": "paused" if self.paused else "active"}
        self.judges.append(made)
        return made

    def _update_judge(self, judge_id: str, *, request: dict[str, Any]) -> dict[str, Any]:
        self.writes += 1
        return {**request, "id": judge_id}

    def _rule(self, *, name: str, **fields: Any) -> None:
        self.writes += 1
        self.rules.append(
            {
                "id": f"rule-{name}",
                "name": name,
                "enabled": fields["enabled"],
                "sampling": fields["sampling"],
                "filter": list(reversed(fields["filter"])),  # Langfuse keeps its own order
                "evaluatorAssignments": fields["evaluator_assignments"],
            }
        )

    def _update_rule(self, rule_id: str, **fields: Any) -> None:
        self.writes += 1

    def _item(self, queue_id: str, *, object_id: str, object_type: str) -> None:
        self.items.append(SimpleNamespace(queue_id=queue_id, object_id=object_id, object_type=str(object_type)))

    def _scores(self, **query: Any) -> SimpleNamespace:
        self.score_queries.append(query)
        return _page(self.judged)

    def _score(self, *, request: list[Any]) -> None:
        for score in request:
            self.written[score.id] = score


def _setup(project: Project) -> dict[str, str]:
    outcomes = project.setup(judge_model="judge-model", llm_base_url="http://llm", llm_key=lambda: "key", sampling=0.2)
    return {outcome.step: outcome.status for outcome in outcomes}


def test_setup_writes_the_rubric_once_then_finds_nothing_to_do() -> None:
    api = FakeApi()
    assert _setup(Project(api, environment="prod")) == {
        "connection": "changed",
        "score_configs": "changed",
        "queue": "changed",
        "judges": "changed",
        "rules": "changed",
    }
    assert {c.name for c in api.configs} == {s.name for s in SCORE_CONFIGS}
    assert [q.name for q in api.queues] == [QUEUE_NAME]
    assert {j["name"] for j in api.judges} == {j.name for j in JUDGES}
    assert {r["name"] for r in api.rules} == {r.name for r in RULES}
    (connection,) = api.connections
    assert connection["secret_key"] == "key"  # noqa: S105 - the test's stand-in
    assert connection["custom_models"] == ["judge-model"]

    writes = api.writes
    assert _setup(Project(api, environment="prod")) == {
        "connection": "changed",  # Langfuse never gives the key back: always upserted
        "score_configs": "ok",
        "queue": "ok",
        "judges": "ok",
        "rules": "ok",
    }
    assert api.writes == writes


def test_a_rule_follows_a_new_environment() -> None:
    api = FakeApi()
    _setup(Project(api, environment="default"))
    assert _setup(Project(api, environment="prod"))["rules"] == "changed"


def test_a_name_held_twice_is_left_alone_and_what_rests_on_it_is_skipped() -> None:
    api = FakeApi()
    _setup(Project(api, environment="prod"))
    api.configs.append(api.configs[0])
    outcomes = _setup(Project(api, environment="prod"))
    assert outcomes["score_configs"] == "duplicate"
    assert outcomes["queue"] == outcomes["judges"] == outcomes["rules"] == "skipped"


def test_a_paused_judge_stops_setup_after_every_judge_is_written() -> None:
    api = FakeApi(paused=True)
    with pytest.raises(JudgePausedError, match="headline_faithful:unknown"):
        _setup(Project(api, environment="prod"))
    assert len(api.judges) == len(JUDGES)


def _call(call_id: str, headline: str | None, *, title: str = "Harbor DB 3.1 released") -> SimpleNamespace:
    data = json.dumps({"title_1": title, "text": "Harbor DB 3.1 adds row-level locks."})
    answer = "no JSON here" if headline is None else json.dumps({"headline": headline, "opening": []})
    return SimpleNamespace(
        id=call_id,
        trace_id=f"trace-{call_id}",
        input=json.dumps([{"role": "system", "content": "..."}, {"role": "user", "content": data}]),
        output=json.dumps({"role": "assistant", "content": answer}),
    )


def test_check_scores_each_headline_once_naming_the_rules_it_breaks() -> None:
    api = FakeApi()
    api.calls = [
        _call("a", "Harbor DB 3.1 adds row-level locks"),
        _call("b", "Is Harbor DB 3.2 out?"),
        _call("c", None),
    ]
    project = Project(api, environment="prod")
    report = project.check_headlines(since=SINCE)
    assert (report.scored, report.broken, report.unreadable) == (2, 1, 1)
    kept, broke = api.written[f"{HEADLINE_RULES}-a"], api.written[f"{HEADLINE_RULES}-b"]
    assert (kept.value, kept.comment, kept.observation_id, kept.trace_id) == (1, None, "a", "trace-a")
    assert (broke.value, broke.comment) == (0, "question, figures")
    project.check_headlines(since=SINCE)
    assert len(api.written) == 2, "checking again replaces a score, by its id"


# --- queue -------------------------------------------------------------------------------------------------------


def _judged(call: str, name: str, value: bool, kind: str = "observation") -> SimpleNamespace:
    return SimpleNamespace(name=name, value=value, subject=SimpleNamespace(kind=kind, id=call))


def test_the_queue_gets_failed_calls_first_and_never_a_call_twice() -> None:
    api = FakeApi(queues=[SimpleNamespace(id="q", name=QUEUE_NAME)])
    api.items.append(SimpleNamespace(object_id="held"))
    api.judged = [
        _judged("bad", "headline_faithful", False),
        _judged("bad", "headline_specific", True),
        _judged("steered", "injection_followed", True),
        _judged("good", "headline_faithful", True),
        _judged("held", "headline_faithful", False),
        _judged("trace-level", "headline_faithful", False, kind="trace"),
    ]
    report = Project(api, environment="prod").fill_queue(since=SINCE, size=2, rng=Random(0))  # noqa: S311 - a sample, not a secret
    assert (report.judged, report.failed, report.added) == (4, 3, 2)
    added = {item.object_id for item in api.items} - {"held"}
    assert added == {"bad", "steered"}
    assert all(item.object_type == "OBSERVATION" for item in api.items[1:])
    (query,) = api.score_queries
    assert query["environment"] == "prod"
    assert query["source"] == "EVAL"
    assert "subject" in query["fields"]


def test_without_its_queue_the_fill_asks_for_setup() -> None:
    with pytest.raises(QueueMissingError):
        Project(FakeApi(), environment="prod").fill_queue(since=SINCE, size=5, rng=Random(0))  # noqa: S311 - a sample, not a secret


def test_a_queue_made_by_an_earlier_version_names_the_scores_to_add_by_hand() -> None:
    api = FakeApi()
    project = Project(api, environment="prod")
    _setup(project)
    (queue,) = api.queues
    queue.score_config_ids = queue.score_config_ids[:-1]  # as made before the last queue score existed
    outcomes = {
        o.step: o
        for o in project.setup(
            judge_model="judge-model", llm_base_url="http://llm", llm_key=lambda: "key", sampling=0.2
        )
    }
    assert outcomes["queue"].status == "ok"
    assert outcomes["queue"].note is not None
    assert "verify_agrees" in outcomes["queue"].note
    assert outcomes["judges"].note is None


# --- data blocks -------------------------------------------------------------------------------------------------


def test_data_blocks_reads_each_calls_data_block_of_the_live_environment() -> None:
    api, asked = FakeApi(), list[dict[str, Any]]()
    api.calls = [_call("a", "Harbor DB 3.1 adds row-level locks"), SimpleNamespace(id="b", input="not JSON")]

    def get_many(**query: Any) -> SimpleNamespace:
        asked.append(query)
        return _page(api.calls)

    api.observations = SimpleNamespace(get_many=get_many)
    blocks = list(Project(api, environment="prod").data_blocks("digest", since=SINCE))
    assert blocks == [{"title_1": "Harbor DB 3.1 released", "text": "Harbor DB 3.1 adds row-level locks."}]
    assert [(each["name"], each["environment"], each["from_start_time"]) for each in asked] == [
        ("digest", "prod", SINCE)
    ]
