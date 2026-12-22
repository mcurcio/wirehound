"""The model eval's runner: candidate models for the ``digest`` role on the same cases, in stages, each call's answer
kept in the results file as soon as it comes, so that no paid call is made twice.

1. **Extract**: one digest call per model and case, with the desk's own prompt and question (``digesting.digest_task``),
   then the desk's own checks (``digesting.stated_facts``).
2. **Verify**: the configured verify model's entailment call on each model's checked facts (``digesting.verify_task``).
   A verify call that fails never makes a new extraction.
3. **Judge**, when one is configured: the ``facts_grounded`` judge on each model's kept facts of each case.
4. **Score** (``app.eval_scores``): the kept facts of all models are embedded, case by case, for the consensus; each
   line's vector is kept too.

A call already kept is never made again, unless it failed and was tried only once: then once more, on the next run. A
verification or judgement is kept for the facts it was asked about and by the model that answered it: when either
changes (a new verify model, a program check that now drops another fact), it is asked again. An ``unavailable``
answer (the endpoint answers nobody now, a rate limit among them) is not kept: the run stops, and the next one goes on
from where it stopped. Half a measurement would look like a result."""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol, final

from pydantic import BaseModel, ConfigDict, Field

from checked_line.untrusted import UntrustedText
from contracts.published import Fact, PreviewRules
from digest_desk.app.digesting import (
    VerifyAnswer,
    digest_task,
    held_facts,
    stated_facts,
    verify_task,
)
from digest_desk.app.eval_cases import EvalCase
from digest_desk.app.eval_scores import Agreement, CaseOutcome, ModelScore, agreement, cheapest, score
from digest_desk.domain.facts import DigestAnswer
from models.port import JudgeDatum, JudgeTask, ModelError, ModelPort, PromptRef, Vector
from primitives.clock import Clock
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

TRIES: Final = 2
"""A failed call is made at most this many times, over all runs."""
_RULES: Final = PreviewRules()
"""A traced data block keeps no page rules: the eval checks quotes with none."""

type Outcome = Literal["ok"] | ModelError


class GroundedAnswer(BaseModel):
    """The ``facts_grounded`` judge's answer, as Langfuse's judges answer: a score and why."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reasoning: UntrustedText
    score: float = Field(ge=0, le=1)
    """The share of the facts that are grounded."""


class ExtractCall(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: Outcome
    tries: int
    seconds: float
    answer: DigestAnswer | None


class VerifyCall(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    by: str
    claims: tuple[str, ...]
    """The lines it was asked about, in order."""
    outcome: Outcome
    tries: int
    seconds: float
    answer: VerifyAnswer | None


class JudgeCall(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    by: str
    claims: tuple[str, ...]
    outcome: Outcome
    tries: int
    seconds: float
    answer: GroundedAnswer | None


class Results(BaseModel):
    """The results file: the cases (kept, so a second run measures the same ones), every call's answer by model and
    case id, and the last table."""

    model_config = ConfigDict(extra="forbid")

    cases: tuple[EvalCase, ...]
    extract: dict[str, dict[str, ExtractCall]] = Field(default_factory=dict)
    verify: dict[str, dict[str, VerifyCall]] = Field(default_factory=dict)
    judge: dict[str, dict[str, JudgeCall]] = Field(default_factory=dict)
    vectors: dict[str, dict[str, Vector]] = Field(default_factory=dict)
    """Each kept line's vector, by embedding model and line: the table can be made again with no call."""
    table: tuple[ModelScore, ...] = ()
    cheapest: str | None = None


class ResultsFile(Protocol):
    def save(self, results: Results) -> None:
        """Replace what the file holds with ``results``, whole, or not at all."""
        ...


class CannotScore(Exception):
    """The embedding model did not answer: the consensus cannot be measured."""


@final
@dataclass(frozen=True, slots=True)
class Judge:
    model: str
    port: ModelPort
    prompt: PromptRef


@final
@dataclass(frozen=True, slots=True)
class EvalRoles:
    """The models of one eval: each candidate by name (in the order given), the verifier, the embedding model, and
    the judge when there is one."""

    candidates: Mapping[str, ModelPort]
    digest_prompt: PromptRef
    verify: ModelPort
    verify_model: str
    verify_prompt: PromptRef
    embed: ModelPort
    embed_model: str
    judge: Judge | None


GROUNDED_JUDGE: Final = "facts_grounded"
"""The judge the eval runs: its prompt is ``packages/evals/src/evals/judges/facts_grounded.md``."""


def judge_prompt(template: str) -> PromptRef:
    """A Langfuse judge prompt for a direct call: each ``{{variable}}`` names the field of the data block that holds
    it, since the data goes in the data block, never into the instructions."""
    text = re.sub(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}", r"(the field `\1` of the JSON object in the user message)", template)
    return PromptRef(name=GROUNDED_JUDGE, version="eval", text=text)


class ModelEval:
    def __init__(self, roles: EvalRoles, results: Results, store: ResultsFile, clock: Clock) -> None:
        self._roles = roles
        self._results = results
        self._store = store
        self._clock = clock

    async def run(self) -> tuple[ModelScore, ...]:
        """Every stage, then the table, which the results file keeps too. Raises ``primitives.errors.Unavailable``
        when an endpoint answers nobody, and :class:`CannotScore`."""
        for model in self._roles.candidates:
            for case in self._results.cases:
                await self._extract(model, case)
        for model in self._roles.candidates:
            for case in self._results.cases:
                await self._verify(model, case)
        if self._roles.judge is not None:
            for model in self._roles.candidates:
                for case in self._results.cases:
                    await self._judge(self._roles.judge, model, case)
        rows = await self._score()
        self._results.table, self._results.cheapest = rows, cheapest(rows)
        self._store.save(self._results)
        return rows

    # --- the stages ----------------------------------------------------------------------------------------------

    async def _extract(self, model: str, case: EvalCase) -> None:
        held = self._results.extract.setdefault(model, {})
        before = held.get(case.id)
        if not _due(before, fresh=True):
            return
        task = digest_task(
            self._roles.digest_prompt,
            title=case.title,
            published_at=case.published_at,
            chunk=case.chunk(),
            about={"item": case.id},
        )
        answered, seconds = await self._timed(model, self._roles.candidates[model], task)
        held[case.id] = ExtractCall(
            outcome=_outcome(answered),
            tries=_tries(before, fresh=True),
            seconds=seconds,
            answer=answered.value if isinstance(answered, Ok) else None,
        )
        self._store.save(self._results)

    async def _verify(self, model: str, case: EvalCase) -> None:
        checked = self._checked(model, case)
        if not checked:
            return
        claims = _lines(checked)
        held = self._results.verify.setdefault(model, {})
        before = held.get(case.id)
        fresh = before is not None and (before.by, before.claims) == (self._roles.verify_model, claims)
        if not _due(before, fresh=fresh):
            return
        task = verify_task(self._roles.verify_prompt, checked, case.chunk(), {"item": case.id})
        answered, seconds = await self._timed(self._roles.verify_model, self._roles.verify, task)
        held[case.id] = VerifyCall(
            by=self._roles.verify_model,
            claims=claims,
            outcome=_outcome(answered),
            tries=_tries(before, fresh=fresh),
            seconds=seconds,
            answer=answered.value if isinstance(answered, Ok) else None,
        )
        self._store.save(self._results)

    async def _judge(self, judge: Judge, model: str, case: EvalCase) -> None:
        kept = self._kept(model, case)
        if not kept:
            return
        claims = _lines(kept)
        held = self._results.judge.setdefault(model, {})
        before = held.get(case.id)
        fresh = before is not None and (before.by, before.claims) == (judge.model, claims)
        if not _due(before, fresh=fresh):
            return
        task = JudgeTask(
            prompt=judge.prompt,
            data={
                "data": {"title": case.title, "published_at": case.published_at, "passages": case.passages},
                "answer": {"facts": tuple(_judged(fact) for fact in kept)},
            },
            answer=GroundedAnswer,
            about={"item": case.id},
        )
        answered, seconds = await self._timed(judge.model, judge.port, task)
        held[case.id] = JudgeCall(
            by=judge.model,
            claims=claims,
            outcome=_outcome(answered),
            tries=_tries(before, fresh=fresh),
            seconds=seconds,
            answer=answered.value if isinstance(answered, Ok) else None,
        )
        self._store.save(self._results)

    async def _score(self) -> tuple[ModelScore, ...]:
        outcomes = {
            model: [self._outcome(model, case) for case in self._results.cases] for model in self._roles.candidates
        }
        agreements: dict[str, list[Agreement]] = {model: [] for model in self._roles.candidates}
        for number in range(len(self._results.cases)):
            kept = {model: outcomes[model][number].kept for model in self._roles.candidates}
            if any(facts is None for facts in kept.values()) or sum(bool(facts) for facts in kept.values()) < 2:
                continue  # a case still waiting is scored once it is done; with one model keeping facts, none agree
            facts = {model: facts or () for model, facts in kept.items()}
            vectors = await self._vectors(facts)
            for model, part in agreement(vectors).items():
                agreements[model].append(part)
        return tuple(
            score(model, outcomes[model], agreements[model], judged=self._roles.judge is not None)
            for model in self._roles.candidates
        )

    # --- reading the kept calls ----------------------------------------------------------------------------------

    def _checked(self, model: str, case: EvalCase) -> tuple[Fact, ...]:
        """The model's stated facts of ``case`` that pass the program's checks; none when its extraction failed."""
        call = self._results.extract.get(model, {}).get(case.id)
        if call is None or call.answer is None:
            return ()
        return stated_facts(call.answer, case.chunk(), rules=_RULES, lang=None).kept

    def _kept(self, model: str, case: EvalCase) -> tuple[Fact, ...] | None:
        """The checked facts the verifier held; ``None`` while they wait for a verification that answered."""
        checked = self._checked(model, case)
        if not checked:
            return ()
        call = self._results.verify.get(model, {}).get(case.id)
        if call is None or call.answer is None or (call.by, call.claims) != (self._roles.verify_model, _lines(checked)):
            return None
        return held_facts(call.answer, checked)

    def _outcome(self, model: str, case: EvalCase) -> CaseOutcome:
        call = self._results.extract.get(model, {}).get(case.id)
        stated = (
            stated_facts(call.answer, case.chunk(), rules=_RULES, lang=None)
            if call is not None and call.answer is not None
            else None
        )
        kept = self._kept(model, case)
        return CaseOutcome(
            case=case,
            failed=None if call is None or call.outcome == "ok" else call.outcome,
            calls=0 if call is None else call.tries,
            seconds=0.0 if call is None else call.seconds,
            stated=0 if call is None or call.answer is None else len(call.answer.facts),
            refused=0 if stated is None else len(stated.refused),
            checked=0 if stated is None else len(stated.kept),
            kept=kept,
            ungrounded=self._ungrounded(model, case, kept),
        )

    def _ungrounded(self, model: str, case: EvalCase, kept: tuple[Fact, ...] | None) -> float | None:
        judge = self._roles.judge
        if judge is None or kept is None:
            return None
        if not kept:
            return 0.0
        call = self._results.judge.get(model, {}).get(case.id)
        if call is None or call.answer is None or (call.by, call.claims) != (judge.model, _lines(kept)):
            return None
        return (1 - call.answer.score) * len(kept)

    # --- calls -----------------------------------------------------------------------------------------------------

    async def _timed[A: BaseModel](
        self, model: str, port: ModelPort, task: JudgeTask[A]
    ) -> tuple[Result[A, ModelError], float]:
        """``task`` answered by ``port``, and the seconds it took; logged, since a run can take hours."""
        started = self._clock.now()
        answered = await port.judge(task)
        if isinstance(answered, Err) and answered.error == "unavailable":
            raise Unavailable(f"the model endpoint, for {model},")
        seconds = (self._clock.now() - started).total_seconds()
        _LOG.info(
            "%s by %s on %s: %s in %.1f s", task.prompt.name, model, task.about["item"], _outcome(answered), seconds
        )
        return answered, seconds

    async def _vectors(self, kept: Mapping[str, Sequence[Fact]]) -> dict[str, tuple[Vector, ...]]:
        """Each model's kept lines as vectors; the lines with none kept yet are embedded in one call, and kept."""
        held = self._results.vectors.setdefault(self._roles.embed_model, {})
        new = list(dict.fromkeys(line for facts in kept.values() for line in _lines(facts) if line not in held))
        if new:
            match await self._roles.embed.embed([UntrustedText(line) for line in new]):
                case Ok(value=vectors):
                    held.update(zip(new, vectors, strict=True))
                    self._store.save(self._results)
                case Err(error="unavailable"):
                    raise Unavailable("the model endpoint, for the embedding model,")
                case Err(error=error):
                    raise CannotScore(f"the embedding model answered {error}: the consensus cannot be measured")
        return {model: tuple(held[line] for line in _lines(facts)) for model, facts in kept.items()}


def _due(call: ExtractCall | VerifyCall | JudgeCall | None, *, fresh: bool) -> bool:
    """Whether a call is to be made: none kept, one kept for other facts or another model, or a failed one tried
    fewer than :data:`TRIES` times."""
    return call is None or not fresh or (call.outcome != "ok" and call.tries < TRIES)


def _tries(before: ExtractCall | VerifyCall | JudgeCall | None, *, fresh: bool) -> int:
    return before.tries + 1 if before is not None and fresh else 1


def _outcome(answered: Result[object, ModelError]) -> Outcome:
    return "ok" if isinstance(answered, Ok) else answered.error


def _lines(facts: Sequence[Fact]) -> tuple[str, ...]:
    return tuple(str(fact.line) for fact in facts)


def _judged(fact: Fact) -> JudgeDatum:
    """A kept fact as the judge reads it, with its passages numbered from 1 as the data shows them."""
    return {
        "line": fact.line,
        "kind": UntrustedText(fact.kind),
        "stance": UntrustedText(fact.stance),
        "attributed_to": fact.attributed_to,
        "figures": tuple(
            {"measure": figure.measure, "value": UntrustedText(figure.value), "unit": UntrustedText(figure.unit or "")}
            for figure in fact.figures
        ),
        "passages": tuple(UntrustedText(str(offset + 1)) for offset in fact.passages),
        "quote": fact.quote,
    }
