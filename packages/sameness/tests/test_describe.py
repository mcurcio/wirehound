"""``describe``: a story is described under the version's guide, by names only, and nothing is invented."""

from typing import TYPE_CHECKING, cast

import pytest
from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from models.port import JudgeTask, ModelError, ModelPort, PromptRef, Vector
from primitives.result import Err, Ok, Result
from sameness.describe import DescribeAnswer, ask_describe
from sameness.judge import Mechanics, SamenessJudge
from sameness.place import NewAnswer, PlaceAnswer, ask_place
from sameness.readings import NewSubject, StoryDescription
from sameness.rendering import story_datum
from sameness.tasks import DescribeTask, ModelFailed, PlaceTask
from sameness.version import ExampleSet, Guide, JudgeVersion

if TYPE_CHECKING:
    from collections.abc import Sequence

    from packages.sameness.tests.conftest import Readings

pytestmark = pytest.mark.anyio

PROMPT = PromptRef(name="describe", version="sha256:" + "2" * 64, text="Describe it.")
PARENT = JudgeVersion(Guide("Same product, same news."), ExampleSet(()))
VERSION = JudgeVersion(Guide("Same event, same news."), ExampleSet(()), parent=PARENT.fingerprint)


class Model:
    """Answers what it is told to and keeps what it was asked."""

    def __init__(self, answer: BaseModel | ModelError) -> None:
        self.answer = answer
        self.asked: list[JudgeTask[BaseModel]] = []

    async def embed(self, texts: "Sequence[UntrustedText]") -> Result[tuple[Vector, ...], ModelError]:
        raise AssertionError("describe embeds nothing")

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        self.asked.append(cast("JudgeTask[BaseModel]", task))
        if isinstance(self.answer, str):
            return Err(self.answer)
        return Ok(cast("A", self.answer))


ANSWER = DescribeAnswer(
    subjects=(UntrustedText("Quillmark"), UntrustedText("QM Labs")),
    happening=UntrustedText("Quillmark 4.2 is out"),
    occurrence=UntrustedText("4.2"),
    happened_at=None,
)


def task(readings: "Readings") -> DescribeTask:
    return DescribeTask(story=readings.story(1, "Quillmark 4.2 released"), version=VERSION, about={"story": "story-1"})


async def test_a_story_is_described_by_names_under_the_versions_guide(readings: "Readings") -> None:
    model = Model(ANSWER)
    port: ModelPort = model
    described = await ask_describe(port, PROMPT, task(readings))
    assert described == Ok(
        StoryDescription(
            subjects=(NewSubject(name=UntrustedText("Quillmark")), NewSubject(name=UntrustedText("QM Labs"))),
            happening=UntrustedText("Quillmark 4.2 is out"),
            occurrence=UntrustedText("4.2"),
            written_under=VERSION.guide.fingerprint,
        )
    )
    assert VERSION.guide.fingerprint != PARENT.guide.fingerprint, "written under this version's guide, not its parent's"
    (asked,) = model.asked
    assert asked.answer is DescribeAnswer
    assert asked.prompt.text == "Describe it.\n\nSame event, same news.\n"
    assert asked.about == {"story": "story-1"}


async def test_the_story_reads_as_place_shows_it_with_the_guide_kept_out_of_the_data(readings: "Readings") -> None:
    asked = task(readings)
    described = Model(ANSWER)
    await ask_describe(described, PROMPT, asked)
    placed = Model(
        PlaceAnswer(
            answer=NewAnswer(
                verdict="new",
                subjects=(),
                happening=UntrustedText("x"),
                occurrence=None,
                happened_at=None,
                follows=None,
            )
        )
    )
    place = PlaceTask(
        report=readings.report("Another"),
        candidates=(asked.story,),
        subjects=(),
        version=VERSION,
        examples=(),
        about={},
    )
    await ask_place(placed, PROMPT, place)
    (sent,) = described.asked
    assert sent.data == {"story": story_datum(asked.story)}
    assert sent.data["story"] == placed.asked[0].data["candidates"][0]  # type: ignore[index]
    assert VERSION.guide.text not in repr(sent.data)


@pytest.mark.parametrize("error", ["unavailable", "malformed"])
async def test_a_model_failure_is_told_and_nothing_is_invented(readings: "Readings", error: ModelError) -> None:
    assert await ask_describe(Model(error), PROMPT, task(readings)) == Err(ModelFailed(error))


async def test_the_judge_describes_with_its_describe_prompt(readings: "Readings") -> None:
    other = PromptRef(name="other", version="sha256:" + "3" * 64, text="Other.")
    model = Model(ANSWER)
    judge = SamenessJudge(models=model, mechanics=Mechanics(other, PROMPT, other), judge_model="judge-1")
    assert isinstance(await judge.describe(task(readings)), Ok)
    assert model.asked[0].prompt.name == "describe"
