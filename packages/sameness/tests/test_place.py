"""``place``: the model is asked with the guide as instructions and everything else as data, and only an answer that
names what it was offered is taken."""

from typing import TYPE_CHECKING, cast
from uuid import UUID

import pytest
from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.port import JudgeTask, ModelError, ModelPort, PromptRef, Vector
from primitives.result import Err, Ok, Result
from sameness.judge import JudgeSetup, Mechanics, SamenessJudge
from sameness.place import NewAnswer, PlaceAnswer, SameAnswer, ask_place
from sameness.readings import KnownSubject, NewSubject, StoryDescription, SubjectId, SubjectReading
from sameness.tasks import ModelFailed, New, NotOffered, PlaceTask, Same
from sameness.version import ExampleSet, Guide, JudgeVersion

if TYPE_CHECKING:
    from collections.abc import Sequence

    from packages.sameness.tests.conftest import Readings

pytestmark = pytest.mark.anyio

PROMPT = PromptRef(name="place", version="sha256:" + "1" * 64, text="How to answer.")
VERSION = JudgeVersion(Guide("Same event, same news."), ExampleSet(()))
KNOWN = SubjectReading(subject_id=SubjectId(UUID(int=11)), name=UntrustedText("Quillmark"))


class Model:
    """Answers what it is told to and keeps what it was asked."""

    def __init__(self, answer: SameAnswer | NewAnswer | ModelError) -> None:
        self.answer = answer
        self.asked: list[JudgeTask[BaseModel]] = []

    async def embed(self, texts: "Sequence[UntrustedText]") -> Result[tuple[Vector, ...], ModelError]:
        raise AssertionError("place embeds nothing")

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        self.asked.append(cast("JudgeTask[BaseModel]", task))
        if isinstance(self.answer, str):
            return Err(self.answer)
        return Ok(cast("A", PlaceAnswer(answer=self.answer)))


def new(follows: StoryId | None = None, *subjects: KnownSubject | NewSubject) -> NewAnswer:
    return NewAnswer(
        verdict="new",
        subjects=subjects,
        happening=UntrustedText("Quillmark 4.2 is out"),
        occurrence=UntrustedText("4.2"),
        happened_at=None,
        follows=follows,
    )


def task(readings: "Readings", *, candidates: int = 1, subjects: bool = True) -> PlaceTask:
    return PlaceTask(
        report=readings.report("Quillmark 4.2 released", "It is out."),
        candidates=tuple(readings.story(number, f"Story {number}") for number in range(1, candidates + 1)),
        subjects=(KNOWN,) if subjects else (),
        version=VERSION,
        examples=(readings.pair("p1", "Example a", "Example b"),),
        about={"placement": "placement-1", "item": "item-1"},
    )


async def test_a_new_story_is_described_under_the_guide(readings: "Readings") -> None:
    model = Model(new(None, KnownSubject(subject_id=KNOWN.subject_id), NewSubject(name=UntrustedText("QM Labs"))))
    port: ModelPort = model
    verdict = await ask_place(port, PROMPT, task(readings, candidates=0))
    assert verdict == Ok(
        New(
            description=StoryDescription(
                subjects=(KnownSubject(subject_id=KNOWN.subject_id), NewSubject(name=UntrustedText("QM Labs"))),
                happening=UntrustedText("Quillmark 4.2 is out"),
                occurrence=UntrustedText("4.2"),
                written_under=VERSION.guide.fingerprint,
            ),
            follows=None,
        )
    ), "asked with no candidates too"
    (asked,) = model.asked
    assert asked.prompt.text == "How to answer.\n\nSame event, same news.\n"
    assert asked.about == {
        "placement": "placement-1",
        "item": "item-1",
        "guide": VERSION.guide.fingerprint,
        "version": VERSION.fingerprint,
    }
    assert set(asked.data) == {"report", "candidates", "subjects", "examples"}
    assert asked.data["candidates"] == ()


async def test_same_names_an_offered_story(readings: "Readings") -> None:
    asked = task(readings, candidates=2)
    story = asked.candidates[1].story_id
    alias = KnownSubject(subject_id=KNOWN.subject_id, alias=UntrustedText("QM"))
    model = Model(SameAnswer(verdict="same", story_id=story, subjects=(alias,)))
    assert await ask_place(model, PROMPT, asked) == Ok(Same(story_id=story, subjects=(alias,)))


@pytest.mark.parametrize("named", ["same", "follows", "subject"])
async def test_an_id_not_offered_is_refused(readings: "Readings", named: str) -> None:
    stranger = StoryId(UUID(int=99))
    unknown = KnownSubject(subject_id=SubjectId(UUID(int=98)))
    answers: dict[str, SameAnswer | NewAnswer] = {
        "same": SameAnswer(verdict="same", story_id=stranger, subjects=(unknown,)),
        "follows": new(stranger, unknown),
        "subject": new(None, KnownSubject(subject_id=KNOWN.subject_id), unknown),
    }
    answer = answers[named]
    first = unknown.subject_id if named == "subject" else stranger
    assert await ask_place(Model(answer), PROMPT, task(readings)) == Err(NotOffered(first))


async def test_a_model_failure_is_told(readings: "Readings") -> None:
    assert await ask_place(Model("unanswered"), PROMPT, task(readings)) == Err(ModelFailed("unanswered"))


async def test_the_judge_asks_with_its_place_prompt_and_records_its_setup(readings: "Readings") -> None:
    other = PromptRef(name="describe", version="sha256:" + "2" * 64, text="Describe.")
    model = Model(new())
    judge = SamenessJudge(models=model, mechanics=Mechanics(PROMPT, other, other), judge_model="judge-1")
    assert judge.setup == JudgeSetup(prompt=PROMPT.version, model="judge-1")  # type: ignore[arg-type]
    assert isinstance(await judge.place(task(readings)), Ok)
    assert model.asked[0].prompt.name == "place"
