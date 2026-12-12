"""The headline judge: the words a reader gets of a story (its headline and summary). Story desk's own question,
apart from sameness: a description is for the judge, words are for the reader (domain page, "Story description").
Moved from PR 2's ``judges.py``; the prompt is ``prompts/headline.v1.md``."""

from typing import final

from checked_line.line import CheckedLine
from models.port import ModelPort, PromptRef
from primitives.result import Result
from sameness.readings import ReportReading
from sameness.tasks import ModelFailed
from story_desk.domain.headline import StoryWords


@final
class WordsJudge:
    def __init__(self, *, models: ModelPort, prompt: PromptRef) -> None:
        raise NotImplementedError

    async def words(self, report: ReportReading, *, earlier: CheckedLine | None) -> Result[StoryWords, ModelFailed]:
        """The headline and summary that tell ``report``; ``earlier``: the headline of the story it follows, so the
        headline says what is new since. A report with no title and no text asks nothing:
        ``headline.words_of(None, title, readable=False)``. A summary only when ``report.readable``."""
        raise NotImplementedError
