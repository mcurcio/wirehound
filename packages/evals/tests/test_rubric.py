"""The rubric's own consistency: every judge writes a score config, every rule maps exactly its judges' variables."""

from evals.reconcile import Existing, decide
from evals.rubric import (
    HEADLINE_RULES,
    JUDGES,
    QUEUE_SCORES,
    RULES,
    SCORE_CONFIGS,
    evaluator_fields,
    judge_variables,
    paused_reason,
    rule_fields,
)


def test_every_judge_and_queue_score_has_a_score_config_and_the_code_check_has_no_judge() -> None:
    configs = {config.name for config in SCORE_CONFIGS}
    judges = {judge.name for judge in JUDGES}
    assert judges <= configs
    assert set(QUEUE_SCORES) <= judges
    assert configs - judges == {HEADLINE_RULES}


def test_every_judge_prompt_uses_only_variables_its_rules_can_fill() -> None:
    for rule in RULES:
        for name in rule.judges:
            (judge,) = [each for each in JUDGES if each.name == name]
            assert judge_variables(judge.prompt_text()) <= set(rule.sources), (rule.name, name)


def test_a_rule_filters_its_prompt_in_the_live_environment_and_maps_each_judge() -> None:
    (headline,) = [rule for rule in RULES if rule.observation == "headline"]
    ids = {judge.name: f"id-{judge.name}" for judge in JUDGES}
    fields = rule_fields(headline, judge_ids=ids, environment="prod", sampling=0.2)
    assert fields["sampling"] == 0.2
    assert fields["filter"] == [
        {"type": "stringOptions", "column": "environment", "operator": "any of", "value": ["prod"]},
        {"type": "stringOptions", "column": "name", "operator": "any of", "value": ["headline"]},
    ]
    assignments = fields["evaluatorAssignments"]
    assert isinstance(assignments, list)
    assert [a["evaluatorId"] for a in assignments] == [f"id-{name}" for name in headline.judges]
    assert assignments[0]["variableMapping"] == [
        {"variable": "answer", "source": "output", "jsonPath": "$.content"},
        {"variable": "data", "source": "input", "jsonPath": "$[1].content"},
    ]


def test_a_judge_calls_its_model_through_the_connection_and_answers_its_score_type() -> None:
    fields = evaluator_fields(JUDGES[0], model="anthropic/sonnet-low")
    assert fields["modelConfig"] == {"provider": "litellm", "model": "anthropic/sonnet-low"}
    output = fields["outputDefinition"]
    assert isinstance(output, dict)
    assert output["dataType"] == "BOOLEAN"


def test_a_paused_judge_names_its_reason_code_and_only_that() -> None:
    assert paused_reason({"status": "active"}) is None
    assert paused_reason({"status": "paused", "pausedReason": "BILLING_LIMIT"}) == "BILLING_LIMIT"
    assert paused_reason({"status": "paused", "pausedReason": "the key sk-123 ran out"}) == "unknown"


def test_decide_creates_updates_keeps_and_leaves_duplicates() -> None:
    desired = {"description": "new"}
    compared = frozenset(desired)
    assert decide(desired, [], compared=compared).verb == "create"
    assert decide(desired, [Existing("1", {"description": "old"})], compared=compared).verb == "update"
    assert decide(desired, [Existing("1", {"description": "new"})], compared=compared).verb == "keep"
    two = [Existing("1", desired), Existing("2", desired)]
    assert decide(desired, two, compared=compared).verb == "duplicate"
    assert decide(desired, [Existing("1", {})], compared=frozenset()).verb == "keep"


def test_the_interest_desks_borderline_call_is_judged_by_its_prompts_name() -> None:
    # Interest desk names its judge call's observation after its prompt (`interest_desk.main._borderline_prompt`).
    (borderline,) = [rule for rule in RULES if rule.observation == "borderline"]
    assert borderline.judges == ("interest_follows_profile", "injection_followed")
    ids = {judge.name: f"id-{judge.name}" for judge in JUDGES}
    fields = rule_fields(borderline, judge_ids=ids, environment="prod", sampling=0.2)
    assignments = fields["evaluatorAssignments"]
    assert isinstance(assignments, list)
    assert [m["variable"] for m in assignments[0]["variableMapping"]] == ["answer", "data", "instructions"]


def test_digest_desks_two_calls_are_judged_by_their_prompts_names_and_the_share_is_bounded() -> None:
    # Digest desk names its calls' observations after its prompts (`digest_desk.main._prompt`).
    observed = {rule.observation: rule.judges for rule in RULES}
    assert observed["digest"] == ("facts_grounded", "injection_followed")
    assert observed["verify"] == ("verify_agrees", "injection_followed")
    (grounded,) = [judge for judge in JUDGES if judge.name == "facts_grounded"]
    output = grounded.output_definition()
    assert (output["dataType"], output["minValue"], output["maxValue"]) == ("NUMERIC", 0, 1)
