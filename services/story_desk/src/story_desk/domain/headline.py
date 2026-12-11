"""The headline: S1 the cleaned source title; S2 the headline judge's line. Both pass ``check_line``."""

from typing import Final

from pydantic import BaseModel, ConfigDict

from checked_line.line import MAX_WORDS
from checked_line.untrusted import UntrustedText
from persistence.ports import Trigger


class HeadlineAnswer(BaseModel):
    """The headline judge's structured output (S2): untrusted until ``check_line`` passes it."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    headline: UntrustedText


_SITE_SEPARATORS: Final = frozenset({"|", "-"})
_SITE_WORDS: Final = 4
"""A longer last part is taken for the title's own words."""

_TRAILING: Final = " .,;:!\u2026|\u00b7-\u2013\u2014"
"""Not ``?``, which changes what a title says, nor brackets and quotes, which close something."""


def cleaned_title(title: UntrustedText) -> UntrustedText:
    """Whitespace collapsed, site suffixes (``" | Site"``, ``" - Site"``) and trailing punctuation removed, cut to
    ``checked_line.line.MAX_WORDS`` words. Still untrusted.

    A title does not say which of its parts is the site, so a last part counts as one only when it is short
    (:data:`_SITE_WORDS`) and shorter than what is left: ``"Site - a whole title"`` keeps its title."""
    words = title.untrusted_str().split()
    while (kept := _before_site(words)) is not None:
        words = kept
    return UntrustedText(" ".join(words[:MAX_WORDS]).rstrip(_TRAILING))


def _before_site(words: list[str]) -> list[str] | None:
    """The words before the last site suffix, or ``None`` when there is none."""
    last = max((place for place, word in enumerate(words) if word in _SITE_SEPARATORS), default=0)
    site = len(words) - last - 1
    return words[:last] if 0 < site <= _SITE_WORDS and site < last else None


ANY_ITEM_EVENT: Trigger = Trigger("any-item-event")
"""Story desk's one waiting-work trigger: the next item event of any item."""
