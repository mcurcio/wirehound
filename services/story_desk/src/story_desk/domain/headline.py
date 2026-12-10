"""The headline: S1 the cleaned source title; S2 the headline judge's line. Both pass ``check_line``."""

from pydantic import BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from persistence.ports import Trigger


class HeadlineAnswer(BaseModel):
    """The headline judge's structured output (S2): untrusted until ``check_line`` passes it."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    headline: UntrustedText


def cleaned_title(title: UntrustedText) -> UntrustedText:
    """Whitespace collapsed, site suffixes (``" | Site"``, ``" - Site"``) and trailing punctuation removed, cut to
    ``checked_line.line.MAX_WORDS`` words. Still untrusted."""
    raise NotImplementedError


ANY_ITEM_EVENT: Trigger = Trigger("any-item-event")
"""Story desk's one waiting-work trigger: the next item event of any item."""
