"""The sameness judge: the one model judgement of "same news", with three questions (system page, ``SamenessJudge``).

It takes no tools (the dual-LLM rule: ``models.port.ModelPort`` has no tools parameter), stores nothing, and knows no
kind of news. Each question lives in its own module (``place``, ``describe``, ``compare``); this class holds what they
share and is what every consumer is given."""

from dataclasses import dataclass
from typing import final

from models.port import ModelPort, PromptRef
from primitives.fingerprint import Fingerprint
from primitives.result import Result
from sameness.compare import ask_compare
from sameness.describe import ask_describe
from sameness.place import ask_place
from sameness.readings import StoryDescription
from sameness.tasks import CompareTask, Comparison, DescribeTask, JudgeError, PlaceTask, Verdict


@final
@dataclass(frozen=True, slots=True)
class Mechanics:
    """The three mechanics prompts: how to answer, never what same news is (that is the guide's). Each
    ``PromptRef.version`` is the fingerprint of its text (``sameness.files.mechanics``)."""

    place: PromptRef
    describe: PromptRef
    compare: PromptRef


@final
@dataclass(frozen=True, slots=True)
class JudgeSetup:
    """What a placement depends on besides the guide and examples: one image ships one prompt to every app."""

    prompt: Fingerprint
    """The ``place`` mechanics prompt's fingerprint."""
    model: str
    """The judge model's name, as the install configures it."""


@final
class SamenessJudge:
    def __init__(self, *, models: ModelPort, mechanics: Mechanics, judge_model: str) -> None:
        """``judge_model`` is the name the models adapter asks for; it is only recorded here (``setup``)."""
        self._models = models
        self._mechanics = mechanics
        self._setup = JudgeSetup(prompt=Fingerprint(mechanics.place.version), model=judge_model)

    @property
    def setup(self) -> JudgeSetup:
        return self._setup

    async def place(self, task: PlaceTask) -> Result[Verdict, JudgeError]:
        """``sameness.place.ask_place``."""
        return await ask_place(self._models, self._mechanics.place, task)

    async def describe(self, task: DescribeTask) -> Result[StoryDescription, JudgeError]:
        """``sameness.describe.ask_describe``."""
        return await ask_describe(self._models, self._mechanics.describe, task)

    async def compare(self, task: CompareTask) -> Result[Comparison, JudgeError]:
        """``sameness.compare.ask_compare``."""
        return await ask_compare(self._models, self._mechanics.compare, task)
