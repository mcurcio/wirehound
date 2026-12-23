"""A chunk's two steps, one model call each: ``state`` (the digest model states its facts and the program checks each,
``domain.facts.checked``) and ``verify`` (the verify model, of another family, says for each stated fact whether the
passages it names entail it). No transaction is open here (rule 3). Each role has its own pinned model, both named in
``made_by``."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from pydantic import BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from contracts.internal.events import ArticleRendered
from contracts.published import Fact, PreviewRules
from digest_desk.domain.article import Makers
from digest_desk.domain.chunks import Chunk
from digest_desk.domain.facts import MAX_FACTS, DigestAnswer, Refusal, checked
from models.port import TRACE_GROUP, TRACE_SESSION, JudgeDatum, JudgeTask, ModelError, ModelPort, PromptRef
from primitives.clock import Clock
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

MAX_MADE_BY: Final = 128
"""``ArticleDigest.made_by`` holds at most this many characters: a longer pair stops the start."""


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    claim: int
    """The claim's position as shown, the first is 1."""
    holds: bool
    """Whether its passages entail it, as its stance puts it."""


class VerifyAnswer(BaseModel):
    """The verify model's structured output: one verdict per claim. A claim with no verdict, or with two that differ,
    does not hold."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    verdicts: tuple[Verdict, ...]


@final
@dataclass(frozen=True, slots=True)
class Roles:
    """One model per role, each with its prompt."""

    digest: ModelPort
    digest_model: str
    digest_prompt: PromptRef
    verify: ModelPort
    verify_model: str
    verify_prompt: PromptRef

    def __post_init__(self) -> None:
        if len(self.makers.made_by) > MAX_MADE_BY:
            raise ValueError(f"the two model names take more than {MAX_MADE_BY} characters together")

    @property
    def makers(self) -> Makers:
        return Makers(digest=self.digest_model, verify=self.verify_model)


class Digesting:
    def __init__(self, roles: Roles, clock: Clock) -> None:
        self._roles = roles
        self._clock = clock

    @property
    def makers(self) -> Makers:
        return self._roles.makers

    async def state(self, chunk: Chunk, article: ArticleRendered) -> Result[tuple[Fact, ...], ModelError]:
        """The facts the digest model states for ``chunk`` that pass the program's checks, ``passages`` within it,
        unplaced and unnumbered; ``Err`` when the call fails, so the chunk waits for a later try (``unavailable``: the
        endpoint answers nobody now, a rate limit among them)."""
        task = digest_task(
            self._roles.digest_prompt,
            title=article.title,
            published_at=article.published_at,
            chunk=chunk,
            about=self._about(article),
        )
        match await self._roles.digest.judge(task):
            case Err() as failed:
                return failed
            case Ok(value=answer):
                pass
        facts = stated_facts(answer, chunk, rules=article.rules, lang=article.lang)
        for why in facts.refused:
            _LOG.info("item %s: a stated fact was dropped (%s)", article.item_id, why)
        return Ok(facts.kept)

    async def verify(
        self, chunk: Chunk, facts: tuple[Fact, ...], article: ArticleRendered
    ) -> Result[tuple[Fact, ...], ModelError]:
        """Those of ``facts``, stated for ``chunk``, whose passages entail them, as given; ``Err`` when the call fails,
        so the chunk waits for a later try, its stated facts kept."""
        match await self._roles.verify.judge(
            verify_task(self._roles.verify_prompt, facts, chunk, self._about(article))
        ):
            case Err() as failed:
                return failed
            case Ok(value=verdicts):
                kept = held_facts(verdicts, facts)
        if len(kept) < len(facts):
            _LOG.info("item %s: %d stated facts not entailed, dropped", article.item_id, len(facts) - len(kept))
        return Ok(kept)

    def _about(self, article: ArticleRendered) -> dict[str, str]:
        return {TRACE_GROUP: str(self._clock.new_id()), TRACE_SESSION: article.item_id, "item": article.item_id}


# The steps of one chunk's digest, each its own function so that every caller runs the one definition: the desk above,
# and the model eval, which keeps each call's answer before the next step.


def digest_task(
    prompt: PromptRef, *, title: UntrustedText, published_at: datetime | None, chunk: Chunk, about: Mapping[str, str]
) -> JudgeTask[DigestAnswer]:
    """The digest model's question for ``chunk``: the article's title and date, and the chunk's passages."""
    return JudgeTask(
        prompt=prompt,
        data={"title": title, "published_at": published_at, "passages": chunk.texts},
        answer=DigestAnswer,
        about=about,
    )


@final
@dataclass(frozen=True, slots=True)
class Stated:
    """A digest answer through the program's checks."""

    kept: tuple[Fact, ...]
    """The facts that pass, in the order stated, without repeats, at most ``MAX_FACTS``: what the verifier reads."""
    refused: tuple[Refusal, ...]
    """The first check each refused fact failed, in the order stated."""


def stated_facts(answer: DigestAnswer, chunk: Chunk, *, rules: PreviewRules, lang: str | None) -> Stated:
    """Each stated fact through ``domain.facts.checked``; a fact whose line repeats one kept is left out."""
    facts: list[Fact] = []
    refused: list[Refusal] = []
    for each in answer.facts:
        match checked(each, chunk, rules=rules, lang=lang):
            case Ok(value=fact) if fact.line not in {kept.line for kept in facts}:
                facts.append(fact)
            case Ok():
                pass
            case Err(error=why):
                refused.append(why)
    return Stated(kept=tuple(facts[:MAX_FACTS]), refused=tuple(refused))


def verify_task(
    prompt: PromptRef, facts: Sequence[Fact], chunk: Chunk, about: Mapping[str, str]
) -> JudgeTask[VerifyAnswer]:
    """The verify model's question: each fact as a claim, with only the passages it names."""
    return JudgeTask(
        prompt=prompt, data={"claims": tuple(_claim(fact, chunk) for fact in facts)}, answer=VerifyAnswer, about=about
    )


def held_facts(answer: VerifyAnswer, facts: Sequence[Fact]) -> tuple[Fact, ...]:
    """The facts whose claims hold, in order."""
    held = _holding(answer, len(facts))
    return tuple(fact for number, fact in enumerate(facts, start=1) if number in held)


def _claim(fact: Fact, chunk: Chunk) -> JudgeDatum:
    """A fact as the verifier reads it: what it says, how the article holds it, and only the passages it names."""
    return {
        "says": fact.line,
        "according_to": fact.attributed_to,
        "denied": fact.stance == "denied",
        "speculative": fact.stance == "speculative",
        "opinion": fact.stance == "opinion",
        "quote": fact.quote,
        "passages": tuple(chunk.texts[offset] for offset in fact.passages),
    }


def _holding(answer: VerifyAnswer, claims: int) -> frozenset[int]:
    said: dict[int, set[bool]] = {}
    for verdict in answer.verdicts:
        said.setdefault(verdict.claim, set()).add(verdict.holds)
    return frozenset(number for number in range(1, claims + 1) if said.get(number) == {True})
