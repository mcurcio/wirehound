"""What a failed placement counts as: whether it is an attempt against the item revision's bound, and why it waits.
No item revision is lost to an outage, however long (moved from PR 2's ``domain.placement``)."""

from typing import Literal

from sameness.tasks import JudgeError

type Stage = Literal["judge", "words"]
"""Which question failed: the sameness judge's ``place``, or the headline judge's words after a verdict."""


def reason_of(error: JudgeError, stage: Stage) -> str:
    """Why an item revision waits, in a closed vocabulary for the waiting-work record, never outside text:
    ``<stage>-model-<error>`` or ``<stage>-not-offered``."""
    raise NotImplementedError


def is_attempt(error: JudgeError, *, others_answered: bool) -> bool:
    """``unavailable``: never. ``unanswered``: when the models have placed another item since this one was last tried
    (``others_answered``): then the endpoint is up and it is the item that gets no answer. ``malformed``, ``refused``,
    ``NotOffered``: always."""
    raise NotImplementedError
