"""A chunk's two steps, one model call each: ``state`` (the digest model states its facts and the program checks each,
``domain.facts.checked``) and ``verify`` (the verify model, of another family, says for each stated fact whether the
passages it names entail it). No transaction is open here (rule 3). Each role has its own pinned model, both named in
``made_by``."""

import logging
from dataclasses import dataclass
from typing import Final, final

from pydantic import BaseModel, ConfigDict

from contracts.internal.events import ArticleRendered
from contracts.published import Fact
from digest_desk.domain.article import Makers
from digest_desk.domain.chunks import Chunk
from digest_desk.domain.facts import MAX_FACTS, DigestAnswer, checked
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
        stated = await self._roles.digest.judge(
            JudgeTask(
                prompt=self._roles.digest_prompt,
                data={"title": article.title, "published_at": article.published_at, "passages": chunk.texts},
                answer=DigestAnswer,
                about=self._about(article),
            )
        )
        match stated:
            case Err() as failed:
                return failed
            case Ok(value=answer):
                pass
        facts: list[Fact] = []
        for each in answer.facts:
            match checked(each, chunk, rules=article.rules, lang=article.lang):
                case Ok(value=fact) if fact.line not in {kept.line for kept in facts}:
                    facts.append(fact)
                case Ok():
                    pass
                case Err(error=why):
                    _LOG.info("item %s: a stated fact was dropped (%s)", article.item_id, why)
        return Ok(tuple(facts[:MAX_FACTS]))

    async def verify(
        self, chunk: Chunk, facts: tuple[Fact, ...], article: ArticleRendered
    ) -> Result[tuple[Fact, ...], ModelError]:
        """Those of ``facts``, stated for ``chunk``, whose passages entail them, as given; ``Err`` when the call fails,
        so the chunk waits for a later try, its stated facts kept."""
        verified = await self._roles.verify.judge(
            JudgeTask(
                prompt=self._roles.verify_prompt,
                data={"claims": tuple(_claim(fact, chunk) for fact in facts)},
                answer=VerifyAnswer,
                about=self._about(article),
            )
        )
        match verified:
            case Err() as failed:
                return failed
            case Ok(value=verdicts):
                held = _holding(verdicts, len(facts))
        kept = tuple(fact for number, fact in enumerate(facts, start=1) if number in held)
        if len(kept) < len(facts):
            _LOG.info("item %s: %d stated facts not entailed, dropped", article.item_id, len(facts) - len(kept))
        return Ok(kept)

    def _about(self, article: ArticleRendered) -> dict[str, str]:
        return {TRACE_GROUP: str(self._clock.new_id()), TRACE_SESSION: article.item_id, "item": article.item_id}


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
