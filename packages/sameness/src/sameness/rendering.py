"""How readings are shown to the model: one rendering for all three questions, so a story reads the same to ``place``,
``describe`` and ``compare``. Everything rendered is data (``models.port.JudgeDatum``), never instructions."""

from checked_line.untrusted import UntrustedText
from models.port import JudgeDatum, PromptRef
from sameness.readings import GradedPair, ReportReading, StoryReading, SubjectReading
from sameness.version import Guide


def instructions(prompt: PromptRef, guide: Guide) -> PromptRef:
    """What every question is asked with: the mechanics prompt's text, then the guide's. The guide is the one trusted
    text besides the prompt (the operator's lens), so it is instructions; everything else is data. Name and version stay
    the mechanics prompt's; the guide's fingerprint reaches the trace through the task's ``about`` (key ``guide``)."""
    return PromptRef(name=prompt.name, version=prompt.version, text=f"{prompt.text.rstrip()}\n\n{guide.text.strip()}\n")


def report_datum(report: ReportReading) -> JudgeDatum:
    """``{"titles": [...], "text" | "excerpt": ..., "seen": ...}``: ``text`` when ``report.readable``; neither when
    there is none."""
    datum: dict[str, JudgeDatum] = {"titles": report.titles}
    if report.text is not None:
        datum["text" if report.readable else "excerpt"] = report.text
    return datum | {"seen": report.seen}


def story_datum(story: StoryReading) -> JudgeDatum:
    """``{"id": ..., "subjects": [...], "happening": ..., "occurrence": ..., "happened_at": ..., "lead": <report>}``."""
    return {"id": story.story_id, **_story(story)}


def _story(story: StoryReading) -> dict[str, JudgeDatum]:
    return {
        "subjects": story.subjects,
        "happening": story.happening,
        "occurrence": story.occurrence,
        "happened_at": story.happened_at,
        "lead": report_datum(story.lead),
    }


def subject_datum(subject: SubjectReading) -> JudgeDatum:
    """``{"id": ..., "name": ..., "aliases": [...]}``."""
    return {"id": subject.subject_id, "name": subject.name, "aliases": subject.aliases}


def example_datum(pair: GradedPair) -> JudgeDatum:
    """``{"a": <story>, "b": <story or report>, "grade": ...}`` with every id left out: an example's stories are never
    among those the model may name. The grade is one of two fixed words, sent as text."""
    b = _story(pair.b) if isinstance(pair.b, StoryReading) else report_datum(pair.b)
    return {"a": _story(pair.a), "b": b, "grade": UntrustedText(pair.grade)}
