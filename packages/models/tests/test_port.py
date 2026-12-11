"""No answer of a model can hold its text as a plain string."""

from typing import Literal, NewType

import pytest
from pydantic import BaseModel

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.port import JudgeTask, PromptRef

Name = NewType("Name", str)
type Alias = str
type Tree = list[Tree] | int

PROMPT = PromptRef(name="p", version="1", text="")


class Inner(BaseModel):
    text: str


class Outer(BaseModel):
    number: int
    inner: tuple[Inner, ...]


class ByNewType(BaseModel):
    name: Name


class ByAlias(BaseModel):
    names: dict[int, Alias | None]


class Whole(BaseModel):
    verdict: Literal["same", "new"]
    story_id: StoryId
    text: UntrustedText
    lines: tuple[CheckedLine, ...]
    tree: Tree
    again: "Whole | None"


@pytest.mark.parametrize(
    ("answer", "place"), [(Outer, "Outer.inner.text"), (ByNewType, "ByNewType.name"), (ByAlias, "ByAlias.names")]
)
def test_an_answer_with_a_plain_string_is_refused(answer: type[BaseModel], place: str) -> None:
    with pytest.raises(TypeError, match=rf"not str: {place}$"):
        JudgeTask(prompt=PROMPT, data={}, answer=answer, about={})


def test_ids_verdicts_and_untrusted_text_are_accepted() -> None:
    JudgeTask(prompt=PROMPT, data={}, answer=Whole, about={})
