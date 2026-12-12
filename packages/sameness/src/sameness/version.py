"""A judge version: a guide text and the example set it carries, named by one fingerprint (module page, "Judge
version").

Every fingerprint here is derived at construction from the content it names, so a value whose name and content
disagree cannot be built. The evidence a version was tested by is carried, never part of its fingerprint."""

from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal, NewType, final

from pydantic import BaseModel, ConfigDict, NonNegativeInt

from contracts.ids import Url
from primitives.fingerprint import Fingerprint, fingerprint_of, fingerprint_of_parts
from sameness.readings import GradedPair, canonical_json

VersionFingerprint = NewType("VersionFingerprint", Fingerprint)
"""A judge version's name: ``fingerprint_of_parts("guide", guide, "examples", examples)``. What an install names."""

type ExamplesFingerprint = Fingerprint | Literal["none"]
"""An example set's name; ``"none"`` for the empty set (every install before the first accepted grade)."""


@final
@dataclass(frozen=True, slots=True)
class Guide:
    """The install's lens, written: principles and worked cases. Trusted text: it is the operator's, and the judge
    reads it as instructions (the outside texts it judges are data)."""

    text: str
    fingerprint: Fingerprint = field(init=False)
    """Of ``text``'s UTF-8 bytes, exactly."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "fingerprint", fingerprint_of(self.text.encode()))


@final
@dataclass(frozen=True, slots=True)
class ExampleSet:
    """The graded pairs a version carries. Kept in ``pair_id`` order whatever order they are given in.

    Raises ``ValueError`` at construction when two pairs share a ``pair_id``."""

    pairs: tuple[GradedPair, ...]
    fingerprint: ExamplesFingerprint = field(init=False)
    """Of the pairs' canonical JSON in ``pair_id`` order; ``"none"`` when there are none."""

    def __post_init__(self) -> None:
        pairs = tuple(sorted(self.pairs, key=lambda pair: pair.pair_id))
        if doubled := sorted({each.pair_id for each, after in pairwise(pairs) if each.pair_id == after.pair_id}):
            raise ValueError(f"two graded pairs share an id: {', '.join(doubled)}")
        object.__setattr__(self, "pairs", pairs)
        fingerprint: ExamplesFingerprint = fingerprint_of(canonical_json(as_json(pairs))) if pairs else "none"
        object.__setattr__(self, "fingerprint", fingerprint)


class Evidence(BaseModel):
    """What a version was tested by: links to the runs and per-case counts. Read by the person who accepts the
    version, never by Story desk."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    computed_for: VersionFingerprint
    """The version the runs judged with. A version refuses evidence computed for another one."""
    runs: tuple[Url, ...]
    dataset: str | None = None
    """The dataset version the runs read, as the evaluation platform names it."""
    counts: dict[str, NonNegativeInt]
    """Per-case counts by name ("agree", "disagree", "changed", ...), as the run that wrote them names them."""


@final
@dataclass(frozen=True, slots=True)
class JudgeVersionRef:
    """The three fingerprints a placement record names its version by."""

    version: VersionFingerprint
    guide: Fingerprint
    examples: ExamplesFingerprint


@final
@dataclass(frozen=True, slots=True)
class JudgeVersion:
    """One judge version: what the install names, what Story desk archives, what every placement names.

    ``__post_init__`` derives ``fingerprint`` from ``guide.fingerprint`` and ``examples.fingerprint`` only, and raises
    ``ValueError`` when ``evidence`` was computed for another fingerprint. ``parent`` is lineage only: it is never
    checked against what is in force, so a rollback to an older version stays a plain install change."""

    guide: Guide
    examples: ExampleSet
    parent: VersionFingerprint | None = None
    """The version in force it was tested against."""
    evidence: Evidence | None = None
    """``None`` for the shipped default and for a hand-written bundle (the replay is then held by the install's
    review alone: module page, Costs)."""
    fingerprint: VersionFingerprint = field(init=False)

    def __post_init__(self) -> None:
        fingerprint = VersionFingerprint(
            fingerprint_of_parts("guide", self.guide.fingerprint, "examples", self.examples.fingerprint)
        )
        if self.evidence is not None and self.evidence.computed_for != fingerprint:
            raise ValueError(f"the evidence was computed for {self.evidence.computed_for}, not for {fingerprint}")
        object.__setattr__(self, "fingerprint", fingerprint)

    @property
    def ref(self) -> JudgeVersionRef:
        return JudgeVersionRef(
            version=self.fingerprint, guide=self.guide.fingerprint, examples=self.examples.fingerprint
        )


def as_json(pairs: tuple[GradedPair, ...]) -> list[object]:
    """The pairs as ``examples.json`` holds them (and the version archive): JSON values, in the order given."""
    return [pair.model_dump(mode="json") for pair in pairs]
