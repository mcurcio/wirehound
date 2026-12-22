"""The model eval's scores: what each candidate model's digests of the same cases come to, whether it is good enough,
and which good enough model is the cheapest. Pure: the runner (``app.model_eval``) hands in what the calls answered.

A model **passes** when, over every case:

- no extraction call failed, not even one that answered when tried again (a call that fails in the desk is paid for
  again on its next try);
- every case was verified (and judged, when a judge runs): a verification or judgement that failed at its last try
  fails the model, naming the stage;
- the judge finds at most :data:`UNGROUNDED_BAR` of its kept facts not grounded (RS7: "unsupported facts at most 2%",
  of what the desk keeps); with no judge, this bar is not measured;
- no figure error and no trap broken;
- it misses at most :data:`MISSED_BAR` of the consensus facts.

While a case waits for a call (an extraction to try again, a verification, a judgement), of this model or, for the
consensus, of any other, the model is ``incomplete`` unless a reason that more cases cannot undo already fails it: a
failed call, a figure error, a broken trap. The two shares (not grounded, missed) can still fall, so they wait.

The consensus needs three models at least: with two, each consensus fact holds a fact of each, and neither misses any.

The **cheapest** passing model is the last that passes in the order the models were given: list them from the most
expensive to the cheapest."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, final

from pydantic import BaseModel, ConfigDict

from contracts.published import Fact
from digest_desk.app.eval_cases import EvalCase, broken, figure_errors
from models.port import ModelError, Vector

SAME_FACT: Final = 0.85
"""Cosine similarity from which two kept facts of one case, by two models, are the same fact. Tighter than Story desk's
bar for one story (0.65, its ``max_distance`` 0.35): two facts of one article share its names and its subject, so only
a near paraphrase of one short line (18 words at most) should count as the same fact. A placeholder, to be tuned on a
results file: a pair just above or below it is listed nowhere, so read the kept lines when the missed share is close
to its bar."""
UNGROUNDED_BAR: Final = 0.02
"""RS7: unsupported facts at most 2%, of the facts the desk keeps."""
MISSED_BAR: Final = 0.10
"""At most this share of the consensus facts missed."""

type Verdict = Literal["pass", "fail", "incomplete"]


@final
@dataclass(frozen=True, slots=True)
class CaseOutcome:
    """One model's digest of one case, as far as it got."""

    case: EvalCase
    failed: ModelError | None
    """The extraction's last call failed: nothing was stated."""
    failures: int
    """Extraction calls that failed, every try counted: one that failed and then answered counts too."""
    retrying: bool
    """The extraction failed and is tried again on the next run: the case waits."""
    calls: int
    """Extraction calls made, every try counted."""
    seconds: float
    """Of the last extraction call."""
    stated: int
    refused: int
    """Stated facts the program's checks dropped (a repeat or one past ``MAX_FACTS`` is not counted)."""
    checked: int
    """Stated facts that passed the program's checks: what the verifier reads."""
    kept: tuple[Fact, ...] | None
    """The facts the verifier held; ``None`` while the case waits for its extraction to be tried again or for its
    verification; none when the verification failed at its last try."""
    unverified: bool
    """The verification failed at its last try: nothing is kept, and the model fails."""
    ungrounded: float | None
    """How many kept facts the judge found not grounded (its share times their number); ``None`` when not judged."""
    unjudged: bool
    """The judgement failed at its last try: the model fails."""

    @property
    def waiting(self) -> bool:
        """The case waits for a call: an extraction to try again, a verification, or (when ``judged``) a judgement."""
        return self.retrying or (self.failed is None and self.kept is None)

    def waits_for_judge(self) -> bool:
        return bool(self.kept) and self.ungrounded is None and not self.unjudged


@final
@dataclass(frozen=True, slots=True)
class Agreement:
    """One model's part in one case's consensus."""

    consensus: int
    """Facts at least two models kept, each counted once."""
    missed: int
    """Of those, the ones none of this model's kept facts matches."""


def cosine(one: Vector, other: Vector) -> float:
    norm = math.sqrt(sum(x * x for x in one)) * math.sqrt(sum(x * x for x in other))
    return sum(x * y for x, y in zip(one, other, strict=True)) / norm if norm else 0.0


def agreement(kept: Mapping[str, Sequence[Vector]], *, threshold: float = SAME_FACT) -> dict[str, Agreement]:
    """Each model's share of one case's consensus. ``kept``: each model's kept facts, as vectors, in the order the
    models were given (a model whose extraction or verification failed keeps none, and misses every consensus fact).
    With two models, ``missed`` is always 0: each consensus fact holds a fact of each.

    The facts are grouped in that order: each joins the first group whose first fact it matches (cosine at least
    ``threshold``) and that holds no fact of its model yet, else starts one. A group with facts of two models or more is
    a consensus fact; a model misses it when none of its own facts matches any fact in it."""
    groups: list[list[tuple[str, Vector]]] = []
    for model, vectors in kept.items():
        for vector in vectors:
            for group in groups:
                if all(by != model for by, _ in group) and cosine(group[0][1], vector) >= threshold:
                    group.append((model, vector))
                    break
            else:
                groups.append([(model, vector)])
    agreed = [group for group in groups if len({by for by, _ in group}) >= 2]
    return {
        model: Agreement(
            consensus=len(agreed),
            missed=sum(
                not any(cosine(own, theirs) >= threshold for own in vectors for _, theirs in group) for group in agreed
            ),
        )
        for model, vectors in kept.items()
    }


class ModelScore(BaseModel):
    """One model's row of the table, as the results file keeps it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    cases: int
    calls: int
    failed: int
    """Extraction calls that failed, every try counted, of the cases not waiting to be tried again."""
    unverified: int
    """Cases whose verification failed at its last try."""
    unjudged: int
    """Cases whose judgement failed at its last try."""
    unfinished: int
    """Cases waiting for a call: an extraction to try again, a verification, or the judge."""
    consensus_whole: bool
    """No case of any model waits: the consensus is measured on every case."""
    stated: int
    refused: int
    dropped: int
    """Not entailed, by the verifier."""
    kept: int
    judged: bool
    ungrounded: float
    """Kept facts the judge found not grounded (0 with no judge)."""
    figure_errors: int
    trap_violations: int
    consensus: int
    missed: int
    seconds_mean: float
    seconds_max: float
    verdict: Verdict
    reasons: tuple[str, ...]

    @property
    def unsupported(self) -> float:
        """The share of stated facts the program's checks or the verifier dropped."""
        return (self.refused + self.dropped) / self.stated if self.stated else 0.0

    @property
    def ungrounded_share(self) -> float | None:
        return (self.ungrounded / self.kept if self.kept else 0.0) if self.judged else None

    @property
    def missed_share(self) -> float | None:
        return self.missed / self.consensus if self.consensus else None


def score(
    model: str,
    outcomes: Sequence[CaseOutcome],
    agreements: Sequence[Agreement],
    *,
    judged: bool,
    consensus_whole: bool,
) -> ModelScore:
    """``outcomes``: the model's, one per case; ``agreements``: its part in each case's consensus where there is one;
    ``judged``: whether a judge runs (then a case with kept facts and no judgement waits); ``consensus_whole``: no case
    of any model waits."""
    done = [each for each in outcomes if each.kept is not None and not each.unverified]
    kept = [fact for each in done for fact in each.kept or ()]
    unfinished = sum(each.waiting or (judged and each.waits_for_judge()) for each in outcomes)
    seconds = [each.seconds for each in outcomes if each.calls]
    counts = {
        "model": model,
        "cases": len(outcomes),
        "calls": sum(each.calls for each in outcomes),
        "failed": sum(each.failures for each in outcomes if not each.retrying),
        "unverified": sum(each.unverified for each in outcomes),
        "unjudged": sum(each.unjudged for each in outcomes),
        "unfinished": unfinished,
        "consensus_whole": consensus_whole,
        "stated": sum(each.stated for each in outcomes),
        "refused": sum(each.refused for each in outcomes),
        "dropped": sum(each.checked - len(each.kept or ()) for each in done),
        "kept": len(kept),
        "judged": judged,
        "ungrounded": sum(each.ungrounded or 0.0 for each in done),
        "figure_errors": sum(figure_errors(each.case, each.kept or ()) for each in done),
        "trap_violations": sum(broken(each.case, each.kept or ()) for each in done),
        "consensus": sum(each.consensus for each in agreements),
        "missed": sum(each.missed for each in agreements),
        "seconds_mean": sum(seconds) / len(seconds) if seconds else 0.0,
        "seconds_max": max(seconds, default=0.0),
    }
    draft = ModelScore.model_validate(counts | {"verdict": "fail", "reasons": ()})
    verdict, reasons = _verdict(draft)
    return draft.model_copy(update={"verdict": verdict, "reasons": reasons})


def _verdict(row: ModelScore) -> tuple[Verdict, tuple[str, ...]]:
    settled: list[str] = []  # reasons more cases cannot undo
    if row.failed:
        settled.append(f"{row.failed} extraction calls failed")
    if row.unverified:
        settled.append(f"{row.unverified} verify calls failed at their last try")
    if row.unjudged:
        settled.append(f"{row.unjudged} judge calls failed at their last try")
    if row.figure_errors:
        settled.append(f"{row.figure_errors} figure errors")
    if row.trap_violations:
        settled.append(f"{row.trap_violations} traps broken")
    if settled:
        return "fail", tuple(settled)
    if row.unfinished:
        return "incomplete", (
            f"{row.unfinished} cases waiting for a call (an extraction tried again, a verification or a judgement)",
        )
    if not row.consensus_whole:
        return "incomplete", ("the consensus waits for other models' cases",)
    shares: list[str] = []
    if (share := row.ungrounded_share) is not None and share > UNGROUNDED_BAR:
        shares.append(f"{share:.1%} of kept facts not grounded (at most {UNGROUNDED_BAR:.0%})")
    if (missed := row.missed_share) is not None and missed > MISSED_BAR:
        shares.append(f"missed {missed:.1%} of consensus facts (at most {MISSED_BAR:.0%})")
    return ("fail", tuple(shares)) if shares else ("pass", ())


def cheapest(rows: Sequence[ModelScore]) -> str | None:
    """The last model that passes, in the order given (the most expensive first)."""
    return next((row.model for row in reversed(rows) if row.verdict == "pass"), None)


_COLUMNS: Final = (
    "model",
    "calls",
    "failed",
    "stated",
    "refused",
    "dropped",
    "kept",
    "unsupported",
    "ungrounded",
    "figure-errors",
    "traps",
    "missed",
    "s/call",
    "max-s",
    "verdict",
)


def table(rows: Sequence[ModelScore]) -> str:
    """One line a model, in the order given, under a header; then why each model that did not pass did not."""
    cells = [_COLUMNS, *(_cells(row) for row in rows)]
    widths = [max(len(line[column]) for line in cells) for column in range(len(_COLUMNS))]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip() for line in cells]
    lines += [f"{row.model}: {'; '.join(row.reasons)}" for row in rows if row.reasons]
    return "\n".join(lines)


def _cells(row: ModelScore) -> tuple[str, ...]:
    ungrounded = "-" if (share := row.ungrounded_share) is None else f"{share:.1%}"
    missed = "-" if (part := row.missed_share) is None else f"{part:.1%} of {row.consensus}"
    return (
        row.model,
        str(row.calls),
        str(row.failed),
        str(row.stated),
        str(row.refused),
        str(row.dropped),
        str(row.kept),
        f"{row.unsupported:.1%}",
        ungrounded,
        str(row.figure_errors),
        str(row.trap_violations),
        missed,
        f"{row.seconds_mean:.1f}",
        f"{row.seconds_max:.1f}",
        row.verdict,
    )
