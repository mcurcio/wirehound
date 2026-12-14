"""``compare``: is ``b`` the same news as ``a``? The model's answer is taken as given, ``unsure`` included."""

from typing import TYPE_CHECKING, cast

import pytest
from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from models.port import JudgeTask, ModelError, ModelPort, PromptRef, Vector
from primitives.result import Err, Ok, Result
from sameness.compare import CompareAnswer, ask_compare
from sameness.judge import Mechanics, SamenessJudge
from sameness.rendering import example_datum, report_datum, story_datum
from sameness.tasks import CompareTask, Comparison, ModelFailed

if TYPE_CHECKING:
    from collections.abc import Sequence

    from packages.sameness.tests.conftest import Readings

from sameness.version import ExampleSet, Guide, JudgeVersion

pytestmark = pytest.mark.anyio

PROMPT = PromptRef(name="compare", version="sha256:" + "4" * 64, text="Compare them.")
VERSION = JudgeVersion(Guide("Same event, same news."), ExampleSet(()))


class Model:
    """Answers what it is told to and keeps what it was asked."""

    def __init__(self, answer: Comparison | ModelError) -> None:
        self.answer = answer
        self.asked: list[JudgeTask[BaseModel]] = []

    async def embed(self, texts: "Sequence[UntrustedText]") -> Result[tuple[Vector, ...], ModelError]:
        raise AssertionError("compare embeds nothing")

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        self.asked.append(cast("JudgeTask[BaseModel]", task))
        if self.answer in ("same-news", "different-news", "unsure"):
            return Ok(cast("A", CompareAnswer(answer=self.answer)))
        return Err(cast("ModelError", self.answer))


def task(readings: "Readings", *, report: bool = False) -> CompareTask:
    return CompareTask(
        a=readings.story(1, "Quillmark 4.2 released"),
        b=readings.report("Quillmark 4.2 is out", "It is out.") if report else readings.story(2, "QM 4.2 ships"),
        version=VERSION,
        examples=(readings.pair("p1", "Example a", "Example b", "different-news"),),
        about={"case": "case-1"},
    )


@pytest.mark.parametrize("answer", ["same-news", "different-news", "unsure"])
async def test_the_answer_is_taken_as_given(readings: "Readings", answer: Comparison) -> None:
    port: ModelPort = Model(answer)
    assert await ask_compare(port, PROMPT, task(readings)) == Ok(answer)


@pytest.mark.parametrize("report", [False, True])
async def test_both_readings_and_the_examples_are_data_and_the_guide_is_instructions(
    readings: "Readings", report: bool
) -> None:
    model = Model("unsure")
    asked = task(readings, report=report)
    await ask_compare(model, PROMPT, asked)
    (sent,) = model.asked
    b = report_datum(asked.b) if report else story_datum(asked.b)  # type: ignore[arg-type]
    assert sent.data == {
        "a": story_datum(asked.a),
        "b": b,
        "examples": tuple(example_datum(pair) for pair in asked.examples),
    }
    assert sent.answer is CompareAnswer
    assert sent.prompt.text == "Compare them.\n\nSame event, same news.\n"
    assert VERSION.guide.text not in repr(sent.data)
    assert sent.about == {"case": "case-1"}


@pytest.mark.parametrize("error", ["unanswered", "malformed"])
async def test_a_model_failure_is_told_and_nothing_is_invented(readings: "Readings", error: ModelError) -> None:
    assert await ask_compare(Model(error), PROMPT, task(readings)) == Err(ModelFailed(error))


async def test_the_judge_compares_with_its_compare_prompt(readings: "Readings") -> None:
    other = PromptRef(name="other", version="sha256:" + "5" * 64, text="Other.")
    model = Model("same-news")
    judge = SamenessJudge(models=model, mechanics=Mechanics(other, other, PROMPT), judge_model="judge-1")
    assert await judge.compare(task(readings)) == Ok("same-news")
    assert model.asked[0].prompt.name == "compare"
