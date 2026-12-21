"""The headline judge scores the headline rules a program decides on each answer, on the decision's trace."""

from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest
from services.story_desk.tests.conftest import NOW, Models

from checked_line.untrusted import UntrustedText
from evals.rubric import HEADLINE_RULES
from models.port import PromptRef
from primitives.result import Ok
from sameness.readings import ReportReading
from story_desk.app.words import WordsJudge
from story_desk.domain.headline import WordsReading

pytestmark = pytest.mark.anyio

_ABOUT = {"placement": "0b6b3a4e-8c1e-4d0a-9f7e-2d3c4b5a6978", "item": "item-1"}


@dataclass
class _Notes:
    noted: list[tuple[dict[str, str], str, bool, str | None]] = field(default_factory=list)

    def note(self, about: Mapping[str, str], *, name: str, kept: bool, comment: str | None) -> None:
        self.noted.append((dict(about), name, kept, comment))


def _reading(title: str, text: str | None = None) -> WordsReading:
    report = ReportReading(
        titles=(UntrustedText(title),),
        text=None if text is None else UntrustedText(text),
        readable=text is not None,
        seen=NOW,
    )
    return WordsReading.of(report, UntrustedText(text or ""))


async def _told(title: str, text: str | None = None) -> _Notes:
    notes = _Notes()
    judge = WordsJudge(models=Models(), prompt=PromptRef("headline", "1", "What happened?"), notes=notes)
    asked = await judge.words(_reading(title, text), earlier=None, about=_ABOUT)
    assert isinstance(asked, Ok)
    return notes


async def test_a_headline_that_keeps_the_rules_is_scored_kept_on_the_decisions_trace() -> None:
    notes = await _told("Acme ships version 2.0 of its editor", "Acme released 2.0 today.")
    ((about, name, kept, comment),) = notes.noted
    assert about["placement"] == _ABOUT["placement"]
    assert (name, kept, comment) == (HEADLINE_RULES, True, None)


async def test_a_headline_that_breaks_rules_is_scored_with_the_rules_it_breaks() -> None:
    notes = await _told("Will Acme ship 3.1?")
    ((_, name, kept, comment),) = notes.noted
    assert (name, kept) == (HEADLINE_RULES, False)
    assert comment == "question"


async def test_without_notes_nothing_is_scored_and_the_words_still_come() -> None:
    judge = WordsJudge(models=Models(), prompt=PromptRef("headline", "1", "What happened?"))
    assert isinstance(await judge.words(_reading("Acme ships"), earlier=None, about=_ABOUT), Ok)
