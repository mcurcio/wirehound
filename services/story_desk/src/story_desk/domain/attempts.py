"""What a failed placement counts as: whether it is an attempt against the item revision's bound, and why it waits.
No item revision is lost to an outage, however long (moved from PR 2's ``domain.placement``)."""

from typing import Final, Literal, assert_never

from sameness.tasks import JudgeError, ModelFailed, NotOffered

type Stage = Literal["judge", "words"]
"""Which question failed: the sameness judge's ``place``, or the headline judge's words after a verdict."""


def reason_of(error: JudgeError, stage: Stage) -> str:
    """Why an item revision waits, in a closed vocabulary for the waiting-work record, never outside text:
    ``<stage>-model-<error>`` or ``<stage>-not-offered``."""
    match error:
        case ModelFailed(error=kind):
            return f"{stage}-model-{kind}"
        case NotOffered():
            return f"{stage}-not-offered"
        case _:
            assert_never(error)


NOBODY_ANSWERED: Final = tuple(reason_of(ModelFailed("unavailable"), stage) for stage in ("judge", "words"))
"""The reasons that say nothing about the item: an outage, or a spent limit."""


def is_attempt(error: JudgeError, *, others_answered: bool) -> bool:
    """``unavailable``: never. ``unanswered``: when the models have placed another item since this one was last tried
    (``others_answered``): then the endpoint is up and it is the item that gets no answer. ``malformed``, ``refused``,
    ``NotOffered``: always."""
    match error:
        case ModelFailed(error="unavailable"):
            return False
        case ModelFailed(error="unanswered"):
            return others_answered
        case ModelFailed(error="malformed" | "refused") | NotOffered():
            return True
    raise AssertionError(error)  # mypy does not narrow a literal field inside a class pattern
