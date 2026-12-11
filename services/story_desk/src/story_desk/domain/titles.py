"""The titles of an item: its page's own, and what each source calls it."""

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from contracts.internal.events import ItemEvidence


def titles_since(evidence: ItemEvidence) -> tuple[tuple[int, UntrustedText], ...]:
    """Every title with the revision that brought it, the newest first; of one revision, the page's first."""
    titles = [(evidence.title_since, evidence.title), *((each.since, each.title) for each in evidence.source_titles)]
    return tuple(sorted(titles, key=lambda each: each[0], reverse=True))


def newest_title(evidence: ItemEvidence) -> UntrustedText:
    """The newest that says something, so an address renamed over an unchanged page goes by its new name."""
    return next((title for _, title in titles_since(evidence) if readable(title)), UntrustedText(""))
