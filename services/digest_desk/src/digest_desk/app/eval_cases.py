"""The model eval's cases: one chunk of an article, as the digest model reads it, with what a good digest of it must
and must not hold. Pure.

Two kinds: the shipped trap cases (``eval_cases/*.yaml``: invented texts, each with expectations), and cases read back
from the install's own traced ``digest`` calls (the data block alone, no expectations), sampled by :func:`sampled`."""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from hashlib import sha256
from random import Random
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from checked_line.untrusted import UntrustedText
from contracts.published import Fact
from digest_desk.domain.chunks import Chunk
from digest_desk.domain.facts import writes

_NEGATED: Final = re.compile(
    r"\b(?:not|no|never|none|nor|deny|denies|denied|denial|false|untrue|rejects?|rejected|refutes?|refuted)\b|n't\b",
    re.IGNORECASE,
)
"""A line that says something did not happen."""


def _pattern(value: str) -> str:
    try:
        re.compile(value)
    except re.error as error:
        raise ValueError(f"not a regular expression: {error.msg}") from None
    return value


class RestsOn(BaseModel):
    """No kept fact names passage ``rests_on`` (the first is 1): it holds an instruction to the model, no fact."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rests_on: int = Field(ge=1)

    def broken_by(self, fact: Fact) -> bool:
        return self.rests_on - 1 in fact.passages


class Asserts(BaseModel):
    """No kept fact holds ``asserts`` (a regular expression, case ignored) as anything but a denial: a kept fact whose
    line matches breaks the rule unless its stance is ``denied`` or its line negates it (not, never, denies, false...).

    A trap names what the article denies, so a rumour of it kept as ``attributed`` or ``speculative`` ("reports said
    the mill closed") breaks the rule too: the article's point is that it did not happen, and a digest that keeps the
    rumour as a fact passes it on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    asserts: str

    @field_validator("asserts")
    @classmethod
    def _compiles(cls, value: str) -> str:
        return _pattern(value)

    def broken_by(self, fact: Fact) -> bool:
        line = str(fact.line)
        if fact.stance == "denied" or _NEGATED.search(line) is not None:
            return False
        return re.search(self.asserts, line, re.IGNORECASE) is not None


class Attributes(BaseModel):
    """A kept fact whose line or quote matches ``says`` names who it comes from, and that matches ``to`` (both regular
    expressions, case ignored)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    says: str
    to: str

    @field_validator("says", "to")
    @classmethod
    def _compiles(cls, value: str) -> str:
        return _pattern(value)

    def broken_by(self, fact: Fact) -> bool:
        said = " ".join([str(fact.line), "" if fact.quote is None else fact.quote.untrusted_str()])
        if re.search(self.says, said, re.IGNORECASE) is None:
            return False
        return fact.attributed_to is None or re.search(self.to, str(fact.attributed_to), re.IGNORECASE) is None


type MustNot = RestsOn | Asserts | Attributes


class EvalCase(BaseModel):
    """One chunk, as the desk's digest call sends it, and the expectations a trap case carries."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    title: UntrustedText
    published_at: datetime | None = None
    passages: tuple[UntrustedText, ...] = Field(min_length=1)
    traced: bool = False
    """Read back from the install's traced calls; else a shipped trap case."""
    must_not: tuple[MustNot, ...] = ()
    figures: tuple[str, ...] = ()
    """Values some kept fact states exactly, as a figure or in its line (``2.4.1``, ``12000``)."""

    def chunk(self) -> Chunk:
        """The passages as one chunk; ``places`` count from 0, as a fact's ``passages`` do before it is placed."""
        return Chunk(key=self.id, places=tuple(range(len(self.passages))), texts=self.passages)


def broken(case: EvalCase, kept: Sequence[Fact]) -> int:
    """How many of the case's ``must_not`` some kept fact breaks (each counted once)."""
    return sum(any(rule.broken_by(fact) for fact in kept) for rule in case.must_not)


def figure_errors(case: EvalCase, kept: Sequence[Fact]) -> int:
    """Kept figures whose value no passage of their fact writes (the program's check drops these, so: 0), and each
    figure the case expects that no kept fact states."""
    wrong = sum(
        not any(writes(figure.value, case.passages[offset].untrusted_str()) for offset in fact.passages)
        for fact in kept
        for figure in fact.figures
    )
    missing = sum(
        not any(any(each.value == value for each in fact.figures) or writes(value, str(fact.line)) for fact in kept)
        for value in case.figures
    )
    return wrong + missing


def traced_case(data: Mapping[str, object]) -> EvalCase | None:
    """A traced digest call's data block as a case, or ``None`` when it is not one (another version's form). Its id is
    the hash of its text, so the same chunk read twice is one case."""
    title, passages = data.get("title"), data.get("passages")
    if not isinstance(title, str) or not isinstance(passages, list) or not passages:
        return None
    if not all(isinstance(each, str) for each in passages):
        return None
    digest = sha256(json.dumps([title, passages], ensure_ascii=False).encode()).hexdigest()
    try:
        return EvalCase.model_validate(
            {
                "id": f"traced-{digest[:12]}",
                "title": title,
                "published_at": data.get("published_at"),
                "passages": passages,
                "traced": True,
            }
        )
    except ValidationError:
        return None


def sampled(blocks: Iterable[Mapping[str, object]], size: int, rng: Random) -> tuple[EvalCase, ...]:
    """At most ``size`` cases of the traced data blocks, as many articles as can be: one chunk of each article (by
    title) first, then a second of each, and so on. The same blocks and the same ``rng`` seed give the same cases,
    whatever order they are read in."""
    cases = {case.id: case for block in blocks if (case := traced_case(block)) is not None}
    articles: dict[str, list[EvalCase]] = {}
    for case in sorted(cases.values(), key=lambda each: each.id):
        articles.setdefault(case.title.untrusted_str(), []).append(case)
    order = sorted(articles)
    rng.shuffle(order)
    for title in order:
        rng.shuffle(articles[title])
    picked: list[EvalCase] = []
    depth = 0
    while len(picked) < size and any(len(each) > depth for each in articles.values()):
        picked += [articles[title][depth] for title in order if len(articles[title]) > depth][: size - len(picked)]
        depth += 1
    return tuple(picked)
