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
    raise NotImplementedError
