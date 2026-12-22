"""The rubric's judges called directly: the same prompt and variables as the live rule, the value read back."""

import pytest
from pydantic import BaseModel

from evals.judging import BooleanVerdict, UnknownJudgeError, judge_call, judged, rule_of
from evals.rubric import judge_prompt
from models.port import ModelError, SentCall
from primitives.result import Err, Ok, Result

pytestmark = pytest.mark.anyio

VARIABLES = {"instructions": "THE INSTRUCTIONS", "data": '{"report": "THE DATA"}', "answer": '{"verdict": "new"}'}


def test_a_judge_is_called_with_its_prompt_and_each_variable_in_place() -> None:
    call = judge_call("placement_agrees", VARIABLES)
    assert "{{" not in call.data
    for value in VARIABLES.values():
        assert value in call.data
    assert call.data.startswith(judge_prompt("placement_agrees").split("{{")[0])
    assert '"value"' in call.instructions
    assert '"reasoning"' in call.instructions


def test_a_judge_the_rubric_does_not_hold_is_refused() -> None:
    with pytest.raises(UnknownJudgeError):
        judge_call("not_a_judge", VARIABLES)
    with pytest.raises(UnknownJudgeError, match="boolean"):
        judge_call("facts_grounded", VARIABLES)


def test_a_judge_is_found_by_the_live_rule_of_its_call() -> None:
    assert rule_of("place").judges == ("placement_agrees", "injection_followed")
    with pytest.raises(UnknownJudgeError):
        rule_of("describe")


class Judges:
    def __init__(self, answer: Result[BooleanVerdict, ModelError]) -> None:
        self.answer = answer
        self.asked: list[tuple[SentCall, str]] = []

    async def replay[A: BaseModel](self, call: SentCall, answer: type[A], *, name: str) -> Result[A, ModelError]:
        self.asked.append((call, name))
        return self.answer  # type: ignore[return-value]


async def test_a_judges_value_and_reasoning() -> None:
    judges = Judges(Ok(BooleanVerdict.model_validate({"reasoning": "It says so.", "value": True})))
    assert await judged(judges, "headline_faithful", VARIABLES) == (True, "It says so.")
    assert judges.asked[0][1] == "headline_faithful"


async def test_a_failed_judge_grades_nothing() -> None:
    value, why = await judged(Judges(Err("unanswered")), "headline_faithful", VARIABLES)
    assert value is None
    assert "unanswered" in why
