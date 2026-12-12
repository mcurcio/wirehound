"""What the sameness judge reads, and what it answers about a story's subjects.

Every reading is built the same way wherever it is built (Story desk placing, the store eval, a bundle's examples), so
one reading of one text is one case everywhere: normalising happens at construction, never at a call site."""

import json
from typing import Annotated, Final, Literal, NewType
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from primitives.fingerprint import Fingerprint, fingerprint_of

SubjectId = NewType("SubjectId", UUID)
"""A subject Story desk holds (UUIDv7, minted by Story desk). The judge only ever names one it was offered."""

PairId = NewType("PairId", str)
"""A graded pair's id, as the grading tool gave it (Langfuse's trace or score id, or a seed case's id)."""

type SubjectName = UntrustedText
"""A name or alias of a subject, as a source or the judge wrote it: data, never instructions."""

type GraderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
"""Who graded a pair, as the install names its graders. Empty is refused at construction: an example that names no
grader cannot exist (module page, design rule 2)."""

type Grade = Literal["same-news", "different-news"]

JUDGED_CHARACTERS: Final = 12_000
"""How much of a text the judge is sent (moved from PR 2's ``judges.py``): news says what is new at its start."""

EMBEDDED_CHARACTERS: Final = 4_000
"""How much of a reading's meaning text is embedded: embedding endpoints refuse long texts, often at 8192 tokens."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


def canonical_json(data: object) -> bytes:
    """The one canonical JSON of the package: sorted keys, two-space indent, UTF-8 as written, a final line end. What a
    bundle's files hold, and what a description's and an example set's fingerprints are taken of."""
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def _judged(text: UntrustedText) -> str:
    """What a reader can see of ``text``, cut at :data:`JUDGED_CHARACTERS`."""
    return readable(text)[:JUDGED_CHARACTERS].strip()


class ReportReading(BaseModel):
    """One item revision as the judge reads it.

    Invariants, applied by the validators: every title and the text are pruned of what a reader cannot see
    (``checked_line.pruning.readable``); titles that say nothing are dropped and each title appears once, the first
    staying first; ``text`` is cut at :data:`JUDGED_CHARACTERS` and is ``None`` when nothing readable remains."""

    model_config = _FROZEN
    kind: Literal["report"] = "report"
    titles: tuple[UntrustedText, ...]
    """Every title of the item: the one it goes by (the newest) first, then the others, newest first."""
    text: UntrustedText | None
    """The page's text when it could be read, else a source's excerpt, else ``None``."""
    readable: bool
    """Whether ``text`` is the page's own text (a summary may be written only from that)."""
    seen: AwareDatetime
    """When the item was last seen."""

    @field_validator("titles")
    @classmethod
    def _titles_pruned(cls, titles: tuple[UntrustedText, ...]) -> tuple[UntrustedText, ...]:
        kept = dict.fromkeys(shown for title in titles if (shown := _judged(title)))
        return tuple(UntrustedText(title) for title in kept)

    @field_validator("text")
    @classmethod
    def _text_pruned(cls, text: UntrustedText | None) -> UntrustedText | None:
        shown = None if text is None else _judged(text)
        return UntrustedText(shown) if shown else None


class KnownSubject(BaseModel):
    """A subject the judge was offered (by id), and maybe a new name this report gives it."""

    model_config = _FROZEN
    kind: Literal["known"] = "known"
    subject_id: SubjectId
    alias: SubjectName | None = None


class NewSubject(BaseModel):
    """A subject none of those offered fits. Code never decides that two names are one subject."""

    model_config = _FROZEN
    kind: Literal["new"] = "new"
    name: SubjectName


type SubjectChoice = Annotated[KnownSubject | NewSubject, Field(discriminator="kind")]


class StoryDescription(BaseModel):
    """The desk's statement of one event, written by the judge from content under one guide."""

    model_config = _FROZEN
    subjects: tuple[SubjectChoice, ...]
    happening: UntrustedText
    """What happened."""
    occurrence: UntrustedText | None = None
    """Which one of its kind ("1.102.305", "the 3 May poll"); ``None`` is unknown, never equal to another."""
    happened_at: AwareDatetime | None = None
    """When it happened, as the content says."""
    written_under: Fingerprint
    """The guide it was written under."""

    @property
    def fingerprint(self) -> Fingerprint:
        """Of its canonical JSON: a placement record names the descriptions it showed the judge by this."""
        return fingerprint_of(canonical_json(self.model_dump(mode="json")))


class SubjectReading(BaseModel):
    """A known subject as the judge is shown it."""

    model_config = _FROZEN
    subject_id: SubjectId
    name: SubjectName
    aliases: tuple[SubjectName, ...] = ()


class StoryReading(BaseModel):
    """A story as the judge reads it: its description, with its subjects by name, and its lead's text."""

    model_config = _FROZEN
    kind: Literal["story"] = "story"
    story_id: StoryId
    subjects: tuple[SubjectName, ...]
    happening: UntrustedText
    occurrence: UntrustedText | None = None
    happened_at: AwareDatetime | None = None
    lead: ReportReading


type Reading = ReportReading | StoryReading


class GradedPair(BaseModel):
    """A pair a named grader marked same news or different news: the only thing that may become an example.

    Constructed only from a grade (M4: Learning's example set; here: a bundle's ``examples.json``), never from a
    judge's verdict or a reader's answer."""

    model_config = _FROZEN
    pair_id: PairId
    a: StoryReading
    b: Annotated[StoryReading | ReportReading, Field(discriminator="kind")]
    grade: Grade
    graded_by: GraderName
    graded_at: AwareDatetime
    source: str | None = None
    """Where the grade came from (the Langfuse score id); only shows where it came from, never read by the judge."""


def meaning_text(reading: Reading) -> UntrustedText:
    """The one rule for what is embedded: a report's titles then its text, a story's lead's; cut at
    :data:`EMBEDDED_CHARACTERS`. Empty for a reading that says nothing."""
    report = reading.lead if isinstance(reading, StoryReading) else reading
    said = (*report.titles, *(() if report.text is None else (report.text,)))
    return UntrustedText("\n".join(each.untrusted_str() for each in said)[:EMBEDDED_CHARACTERS].strip())


def reading_fingerprint(reading: Reading) -> Fingerprint:
    """Of :func:`meaning_text`: two readings that embed alike are one case (the vectors cache key; the picker's "never
    the case itself")."""
    return fingerprint_of(meaning_text(reading).untrusted_str().encode())
