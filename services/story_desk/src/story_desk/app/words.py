"""The headline judge: the words a reader gets of a story (its headline and summary). Story desk's own question,
apart from sameness: a description is for the judge, words are for the reader (domain page, "Story description").
Moved from PR 2's ``judges.py``; the prompt is ``prompts/headline.v1.md``."""

from typing import final

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from models.port import JudgeDatum, JudgeTask, ModelPort, PromptRef
from primitives.result import Err, Ok, Result
from sameness.readings import ReportReading
from sameness.tasks import ModelFailed
from story_desk.domain.headline import HeadlineAnswer, StoryWords, words_of


@final
class WordsJudge:
    def __init__(self, *, models: ModelPort, prompt: PromptRef) -> None:
        self._models = models
        self._prompt = prompt

    async def words(self, report: ReportReading, *, earlier: CheckedLine | None) -> Result[StoryWords, ModelFailed]:
        """The headline and summary that tell ``report``; ``earlier``: the headline of the story it follows, so the
        headline says what is new since. A report with no title and no text asks nothing:
        ``headline.words_of(None, title, readable=False)``. A summary only when ``report.readable``.

        The data is the prompt's: ``title_1``, ``title_2``, ... (the one it goes by first), ``text`` or ``excerpt``,
        ``seen``, and ``earlier_headline``."""
        title = report.titles[0] if report.titles else UntrustedText("")
        if not report.titles and report.text is None:
            return Ok(words_of(None, title, readable=False))
        data: dict[str, JudgeDatum] = {f"title_{place}": each for place, each in enumerate(report.titles, start=1)}
        if report.text is not None:
            data["text" if report.readable else "excerpt"] = report.text
        data["seen"] = report.seen
        if earlier is not None:
            data["earlier_headline"] = earlier
        task = JudgeTask(prompt=self._prompt, data=data, answer=HeadlineAnswer, about={"question": "words"})
        match await self._models.judge(task):
            case Ok(value=answer):
                return Ok(words_of(answer, title, readable=report.readable))
            case Err(error=error):
                return Err(ModelFailed(error))
