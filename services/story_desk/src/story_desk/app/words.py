"""The headline judge: the words a reader gets of a story (its headline and summary). Story desk's own question,
apart from sameness: a description is for the judge, words are for the reader. The prompt is
``prompts/headline.v2.md``."""

from collections.abc import Mapping, Sequence
from typing import final

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from evals import headline_rules
from evals.rubric import HEADLINE_RULES
from models.port import JudgeDatum, JudgeTask, ModelPort, NoNotes, PromptRef, TraceNotes
from primitives.result import Err, Ok, Result
from sameness.tasks import ModelFailed
from story_desk.domain.headline import HeadlineAnswer, StoryWords, WordsReading, words_of


@final
class WordsJudge:
    def __init__(self, *, models: ModelPort, prompt: PromptRef, notes: TraceNotes | None = None) -> None:
        """``notes``: where each answer's headline rules are scored (``evals.headline_rules``); none by default."""
        self._models = models
        self._prompt = prompt
        self._notes: TraceNotes = notes or NoNotes()

    async def words(
        self, reading: WordsReading, *, earlier: CheckedLine | None, about: Mapping[str, str] | None = None
    ) -> Result[StoryWords, ModelFailed]:
        """The headline and summary that tell ``reading``; ``earlier``: the headline of the story it follows, so the
        headline says what is new since. A reading with no title and no text asks nothing:
        ``headline.words_of(None, title, readable=False)``. A summary only when its report is readable and it holds a
        text.

        The data is the prompt's: ``title_1``, ``title_2``, ... (the one it goes by first), ``text`` or ``excerpt``,
        ``seen``, and ``earlier_headline``. ``about``: the decision's ids, for the trace only (``JudgeTask.about``), so
        the words share the trace of the placement they follow."""
        report = reading.report
        title = report.titles[0] if report.titles else UntrustedText("")
        if not report.titles and reading.text is None:
            return Ok(words_of(None, title, readable=False))
        data: dict[str, JudgeDatum] = {f"title_{place}": each for place, each in enumerate(report.titles, start=1)}
        if reading.text is not None:
            data["text" if report.readable else "excerpt"] = reading.text
        data["seen"] = report.seen
        if earlier is not None:
            data["earlier_headline"] = earlier
        task = JudgeTask(
            prompt=self._prompt, data=data, answer=HeadlineAnswer, about={**(about or {}), "question": "words"}
        )
        match await self._models.judge(task):
            case Ok(value=answer):
                self._note_rules(answer, report.titles, reading.text, about or {})
                return Ok(words_of(answer, title, readable=report.readable and reading.text is not None))
            case Err(error=error):
                return Err(ModelFailed(error))

    def _note_rules(
        self,
        answer: HeadlineAnswer,
        titles: Sequence[UntrustedText],
        text: UntrustedText | None,
        about: Mapping[str, str],
    ) -> None:
        """The headline rules a program decides, checked on the answer as the judge gave it (before ``check_line``)
        against the titles and text it was given, and scored on the decision's trace as ``headline_rules``."""
        sources = "\n".join(each.untrusted_str() for each in (*titles, *(() if text is None else (text,))))
        checked = headline_rules.check(answer.headline.untrusted_str(), sources)
        self._notes.note(
            about,
            name=HEADLINE_RULES,
            kept=checked.kept,
            # As `evals-check` writes it: the rules broken, or none.
            comment=", ".join(checked.broken) or None,
        )
