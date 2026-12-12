"""What ``store-eval`` prints: the store eval's measurements as one plain report for a person and a pull request."""

from collections.abc import Sequence

from primitives.fingerprint import Fingerprint
from sameness.version import VersionFingerprint
from story_desk.app.store_eval import Measured


def report(
    measured: Sequence[Measured],
    *,
    judge_model: str,
    embed_model: str,
    finder: Fingerprint,
    version: VersionFingerprint,
) -> str:
    """In order: one line naming the judge and embedding models, the finder and the judge version and the number of
    cases; each wrong join, then each wrong split, by case id with its label and answer; the two totals; how many
    seconds' first stories the finder found, overall and among the ``aliases`` cases; model calls and seconds per item
    (mean and the largest); then one line per case (found, label, answer, calls, seconds, id), sorted by id. A
    ``follows`` judged ``new`` (or the reverse) is listed and counted in neither total."""
    joins = [each for each in measured if each.wrong_join]
    splits = [each for each in measured if each.wrong_split]
    calls = [each.model_calls for each in measured]
    seconds = [each.seconds for each in measured]
    return "\n".join(
        [
            f"judge {judge_model}, embeddings {embed_model}, finder {finder}, version {version}, {len(measured)} cases",
            *(_wrong("wrong join ", each) for each in joins),
            *(_wrong("wrong split", each) for each in splits),
            f"{len(joins)} wrong joins (news lost), {len(splits)} wrong splits (news repeated)",
            f"the first's story among the second's candidates: {_found(measured)} cases, "
            f"{_found([each for each in measured if each.case.aliases])} aliases cases",
            f"per item: {_mean(calls):.1f} model calls (most {max(calls, default=0)}), "
            f"{_mean(seconds):.2f} seconds (most {max(seconds, default=0.0):.2f})",
            "",
            "found  label    answer       calls  seconds  case",
            *(
                f"{'yes' if each.found_first else 'no':5}  {each.case.label:7}  {each.answer:11}  "
                f"{each.model_calls:5}  {each.seconds:7.2f}  {each.case.id}"
                for each in sorted(measured, key=lambda each: each.case.id)
            ),
        ]
    )


def _wrong(kind: str, each: Measured) -> str:
    return f"{kind}  {each.case.id}: {each.case.label}, judged {each.answer}"


def _found(measured: Sequence[Measured]) -> str:
    """Of how many the first item's story was among the second's candidates."""
    return f"{sum(each.found_first for each in measured)} of {len(measured)}"


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0
