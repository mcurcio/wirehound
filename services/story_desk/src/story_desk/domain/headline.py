"""The words of a story: one checked headline, which there always is, and a summary of checked sentences, as long as
the story needs (an opening, then key points), when its lead's page could be read."""

import html
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, final

from pydantic import BaseModel, ConfigDict

from checked_line import pruning
from checked_line.line import MAX_CHARACTERS, MAX_WORDS, CheckedLine, LineRefusal, check_line
from checked_line.pruning import pruned
from checked_line.untrusted import UntrustedText
from contracts.published import CitedLine, KeyPoint, Summary
from persistence.ports import Trigger
from primitives.result import Err, Ok
from sameness.readings import ReportReading

WORDS_CHARACTERS: Final = 60_000
"""How much of a page's text the headline judge reads (placeholder): enough of nearly any article to sum all of it up,
where the sameness judge needs only its start (``sameness.readings.JUDGED_CHARACTERS``). The two vary apart."""

MAX_SUMMARY_SENTENCES: Final = 30
"""A safety bound on one summary's sentences, opening first (placeholder): against a model that runs on, never a
length a story is asked to have. No consumer relies on it; it is no part of the wire contract."""


@final
@dataclass(frozen=True, slots=True)
class WordsReading:
    """What the headline judge reads of one item revision: the sameness reading's titles, readability and time
    (``report``), with the page's own text cut at :data:`WORDS_CHARACTERS` in place of the sameness judge's cut.
    Built only by :meth:`of`."""

    report: ReportReading
    text: UntrustedText | None
    """The page's text when ``report.readable``, pruned of what a reader cannot see
    (``checked_line.pruning.readable``) and cut at :data:`WORDS_CHARACTERS`; else ``report.text`` (a source's
    excerpt, or ``None``). ``None`` when nothing readable remains."""

    @classmethod
    def of(cls, report: ReportReading, page_text: UntrustedText) -> "WordsReading":
        """``page_text``: the item's evidence text (``ItemEvidence.text``); read only when ``report.readable``."""
        if not report.readable:
            return cls(report=report, text=report.text)
        shown = pruning.readable(page_text)[:WORDS_CHARACTERS].strip()
        return cls(report=report, text=UntrustedText(shown) if shown else None)


class HeadlineAnswer(BaseModel):
    """The headline judge's structured output: untrusted until ``check_line`` passes it. ``opening``: what happened, to
    whom or what, and when; ``key_points``: one sentence for each fact a reader needs to retell the story without the
    original. No count is asked: as many as the story needs."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    headline: UntrustedText
    opening: tuple[UntrustedText, ...]
    key_points: tuple[UntrustedText, ...]


@final
@dataclass(frozen=True, slots=True)
class StoryWords:
    """What a reader gets to read of a story: its headline, and its summary when there is one."""

    headline: CheckedLine
    summary: Summary | None


def words_of(answer: HeadlineAnswer | None, title: UntrustedText, *, readable: bool) -> StoryWords:
    """A story's words from the judge's answer (``None``: there is none) and the title of the item that founds it.
    ``readable``: whether the judge had a text to sum up; without one there is no summary, whatever it wrote.

    Every sentence goes through ``check_line``; one that fails is left out. With no opening sentence left, the first
    key point left opens. At most :data:`MAX_SUMMARY_SENTENCES` are kept, the opening's first. No summary (``None``)
    when no sentence is left: never an empty one."""
    if answer is None:
        return StoryWords(headline=headline_of(None, title), summary=None)
    return StoryWords(headline=headline_of(answer.headline, title), summary=_summary(answer) if readable else None)


def _summary(answer: HeadlineAnswer) -> Summary | None:
    opening, key_points = _checked(answer.opening), _checked(answer.key_points)
    if not opening:
        opening, key_points = key_points[:1], key_points[1:]
    if not opening:
        return None
    opening = opening[:MAX_SUMMARY_SENTENCES]
    kept = key_points[: MAX_SUMMARY_SENTENCES - len(opening)]
    return Summary(
        opening=tuple(CitedLine(line=each) for each in opening),
        key_points=tuple(KeyPoint(id=f"k{place}", line=each) for place, each in enumerate(kept, start=1)),
    )


def _checked(sentences: tuple[UntrustedText, ...]) -> tuple[CheckedLine, ...]:
    return tuple(checked.value for each in sentences if isinstance(checked := check_line(pruned(each)), Ok))


def headline_of(written: UntrustedText | None, title: UntrustedText) -> CheckedLine:
    """The first that passes ``check_line``: what the judge wrote, the same made harmless, the item's title, the same
    made harmless, ``Untitled story``. So no headline can keep an item from being told."""
    for candidate in _candidates(written, title):
        if isinstance(checked := check_line(UntrustedText(candidate)), Ok):
            return checked.value
    return _UNTITLED


def _candidates(written: UntrustedText | None, title: UntrustedText) -> Iterator[str]:
    lines = [] if written is None else [_as_seen(written)]
    for line in (*lines, cleaned_title(UntrustedText(_as_seen(title))).untrusted_str()):
        yield line
        yield _harmless(line)
        # The check sees through full-width letters and dots; only here are they written as it reads them.
        yield _harmless(unicodedata.normalize("NFKC", line))


def _as_seen(text: UntrustedText) -> str:
    """HTML entities decoded, once, and nothing left that cannot be seen."""
    return pruned(UntrustedText(html.unescape(text.untrusted_str()))).untrusted_str()


def _refused(line: str) -> LineRefusal | None:
    match check_line(UntrustedText(line)):
        case Ok():
            return None
        case Err(error=refusal):
            return refusal


def _untitled() -> CheckedLine:
    match check_line(UntrustedText("Untitled story")):
        case Ok(value=line):
            return line
        case Err(error=refusal):
            raise AssertionError(refusal)


_UNTITLED: Final = _untitled()

_CONTROL: Final = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
_TAG: Final = re.compile(r"<[a-z/!?|][^<>]*>", re.IGNORECASE)
_URL: Final = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]*://|\bwww\.|\b(?:mailto|tel|sms|javascript|data|magnet):(?=\S))\S*", re.IGNORECASE
)
_AT: Final = re.compile(r"(?P<joined>(?<=\w))?@(?=\w)")
_INNER_DOT: Final = re.compile("(?<=\\S)[.\u3002](?=\\S)")
_LINK_TEXT_END: Final = re.compile(r"\]\s?[(\[]")
_FIRST_SIGN: Final = re.compile(r"^(?:(?:#+|>+|[-+*]|[0-9]{1,9}[.)])(?:\s+|$))+|^#+")
_SIGNS: Final = re.compile(r"[<>`*~\[\]]|(?<!\w)_+|_+(?!\w)")


def _harmless(line: str) -> str:
    """``line`` without what ``check_line`` refuses, as far as what is left still says the same: a URL goes, a host name
    loses its dots, a mention its ``@``, markup its signs, and a line over the limit its end. Not everything can be made
    harmless: a line that gives a model an instruction stays refused."""
    text = _CONTROL.sub("", " ".join(line.split()))
    text = _word_by_word(_URL.sub(" ", _TAG.sub(" ", text)))
    if _refused(_cut(text)) == "markup":
        # Once more word by word: signs can have kept a name apart from its dot.
        text = _word_by_word(_SIGNS.sub("", _FIRST_SIGN.sub("", _LINK_TEXT_END.sub(" ", text))))
    return _cut(text)


def _word_by_word(text: str) -> str:
    return " ".join(_word(word) for word in text.split())


def _word(word: str) -> str:
    if len(word) > MAX_CHARACTERS:  # else it is refused for its length, and not for the host it can name
        word = f"{word[: MAX_CHARACTERS - 1]}\u2026"
    if html.unescape(word) != word:
        word = word.replace("&", " ")
    word = _AT.sub(lambda at: "" if at["joined"] is None else " ", word)
    return _INNER_DOT.sub(" ", word) if _refused(word) == "link-or-host" else word


def _cut(text: str) -> str:
    words = text.split()
    line = " ".join(words[:MAX_WORDS])
    if len(line) > MAX_CHARACTERS:
        # At a word, if there is more than one. A cut inside one can leave half of an emoji: what is hidden in it goes.
        start = line[:MAX_CHARACTERS]
        line = start.rpartition(" ")[0] or pruned(UntrustedText(start[:-1])).untrusted_str()
    elif len(words) <= MAX_WORDS:
        return line
    return f"{line.rstrip(_TRAILING)}\u2026"


_SITE_SEPARATORS: Final = frozenset({"|", "-"})
_SITE_WORDS: Final = 4
"""A longer last part is taken for the title's own words."""

_TRAILING: Final = " .,;:!\u2026|\u00b7-\u2013\u2014"
"""Not ``?``, which changes what a title says, nor brackets and quotes, which close something."""


def cleaned_title(title: UntrustedText) -> UntrustedText:
    """Whitespace collapsed, site suffixes (``" | Site"``, ``" - Site"``) and trailing punctuation removed. Still
    untrusted.

    A title does not say which of its parts is the site, so a last part counts as one only when it is short
    (:data:`_SITE_WORDS`) and shorter than what is left: ``"Site - a whole title"`` keeps its title."""
    words = title.untrusted_str().split()
    while (kept := _before_site(words)) is not None:
        words = kept
    return UntrustedText(" ".join(words).rstrip(_TRAILING))


def _before_site(words: list[str]) -> list[str] | None:
    """The words before the last site suffix, or ``None`` when there is none."""
    last = max((place for place, word in enumerate(words) if word in _SITE_SEPARATORS), default=0)
    site = len(words) - last - 1
    return words[:last] if 0 < site <= _SITE_WORDS and site < last else None


ANY_ITEM_EVENT: Trigger = Trigger("any-item-event")
"""Story desk's one waiting-work trigger: the next item event of any item."""
