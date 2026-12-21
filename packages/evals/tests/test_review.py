"""The review pick: failed calls first, up to two thirds; passes fill the rest; either kind tops the other up."""

from random import Random

import pytest

from evals.review import JudgedCall, JudgeScore, judged_calls, pick


def test_a_call_fails_on_a_false_judge_or_a_true_injection_and_unread_judges_are_ignored() -> None:
    calls = judged_calls(
        [
            JudgeScore("a", "headline_faithful", True),
            JudgeScore("a", "injection_followed", False),
            JudgeScore("b", "headline_specific", False),
            JudgeScore("c", "injection_followed", True),
            JudgeScore("d", "some_other_score", False),
        ]
    )
    assert calls == (
        JudgedCall("a", ()),
        JudgedCall("b", ("headline_specific",)),
        JudgedCall("c", ("injection_followed",)),
    )


def _calls(failed: int, passed: int) -> list[JudgedCall]:
    return [JudgedCall(f"f{i}", ("x",)) for i in range(failed)] + [JudgedCall(f"p{i}", ()) for i in range(passed)]


@pytest.mark.parametrize(
    ("failed", "passed", "size", "want_failed", "want_passed"),
    [
        (20, 20, 15, 10, 5),
        (2, 20, 15, 2, 13),
        (20, 1, 15, 14, 1),
        (1, 1, 15, 1, 1),
        (5, 5, 0, 0, 0),
    ],
)
def test_the_pick_weighs_failures_and_tops_up(
    failed: int, passed: int, size: int, want_failed: int, want_passed: int
) -> None:
    chosen = pick(_calls(failed, passed), held=frozenset(), size=size, rng=Random(1))  # noqa: S311 - a sample, not a secret
    assert sum(1 for c in chosen if c.failed) == want_failed
    assert sum(1 for c in chosen if not c.failed) == want_passed


def test_the_pick_leaves_out_what_the_queue_holds() -> None:
    chosen = pick(_calls(2, 0), held=frozenset({"f0"}), size=5, rng=Random(1))  # noqa: S311 - a sample, not a secret
    assert [c.observation_id for c in chosen] == ["f1"]


def test_a_negative_size_is_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        pick([], held=frozenset(), size=-1, rng=Random(1))  # noqa: S311 - a sample, not a secret
