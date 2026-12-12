"""How readings are shown to the model: one rendering for all three questions, so a story reads the same to ``place``,
``describe`` and ``compare``. Everything rendered is data (``models.port.JudgeDatum``), never instructions."""

from models.port import JudgeDatum, PromptRef
from sameness.readings import GradedPair, ReportReading, StoryReading, SubjectReading
from sameness.version import Guide


def instructions(prompt: PromptRef, guide: Guide) -> PromptRef:
    """What every question is asked with: the mechanics prompt's text, then the guide's. The guide is the one trusted
    text besides the prompt (the operator's lens), so it is instructions; everything else is data. Name and version stay
    the mechanics prompt's; the guide's fingerprint reaches the trace through the task's ``about`` (key ``guide``)."""
    raise NotImplementedError


def report_datum(report: ReportReading) -> JudgeDatum:
    """``{"titles": [...], "text" | "excerpt": ..., "seen": ...}``: ``text`` when ``report.readable``."""
    raise NotImplementedError


def story_datum(story: StoryReading) -> JudgeDatum:
    """``{"id": ..., "subjects": [...], "happening": ..., "occurrence": ..., "happened_at": ..., "lead": <report>}``."""
    raise NotImplementedError


def subject_datum(subject: SubjectReading) -> JudgeDatum:
    """``{"id": ..., "name": ..., "aliases": [...]}``."""
    raise NotImplementedError


def example_datum(pair: GradedPair) -> JudgeDatum:
    """``{"a": <story>, "b": <story or report>, "grade": ...}`` with every id left out: an example's stories are never
    among those the model may name."""
    raise NotImplementedError
