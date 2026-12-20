"""The headline prompt's rules a program can decide (``story_desk/prompts/headline.v2.md``), checked on one answer.
Pure: no I/O. What needs judgment (faithful, specific) is the judges'; these are the rules a judge would only blur.

Each rule is named; ``check`` answers the names of those the headline breaks, so the score's comment says which."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, final

MAX_WORDS: Final = 18

_ADDRESS: Final = re.compile(
    r"(?i)(\b[a-z][a-z0-9+.-]*://|\bwww\.|\b[a-z0-9-]+\.(com|org|net|io|dev|ai|app|co|news|tech|info)\b)"
)
_MARKUP: Final = re.compile(r"[<>*_`#@\[\]]")
_FIGURE: Final = re.compile(r"[0-9][0-9.,:%/x-]*[0-9%]|[0-9]")


@final
@dataclass(frozen=True, slots=True)
class Checked:
    """The headline checked, and the rules it breaks (empty when it keeps them all)."""

    headline: str
    broken: tuple[str, ...]

    @property
    def kept(self) -> bool:
        return not self.broken


def check(headline: str, sources: str) -> Checked:
    """The rules ``headline`` breaks. ``sources``: the item's titles and text, where every figure must appear as is.

    - ``words``: more than ``MAX_WORDS`` words.
    - ``address``: a link or web address.
    - ``question``: a question mark.
    - ``markup``: markup, a hashtag or an at sign.
    - ``figures``: a number, version or date the titles and text do not hold exactly."""
    broken = []
    if len(headline.split()) > MAX_WORDS:
        broken.append("words")
    if _ADDRESS.search(headline):
        broken.append("address")
    if "?" in headline:
        broken.append("question")
    if _MARKUP.search(headline):
        broken.append("markup")
    if any(figure not in sources for figure in _FIGURE.findall(headline)):
        broken.append("figures")
    return Checked(headline=headline, broken=tuple(broken))


def sources_of(data: Mapping[str, object]) -> str:
    """The titles and the text (or excerpt) of the headline prompt's data block, joined, for ``check``."""
    parts = [value for key, value in data.items() if _is_source(key) and isinstance(value, str)]
    return "\n".join(parts)


def _is_source(key: str) -> bool:
    return key.startswith("title_") or key in ("text", "excerpt")


def headline_of(answer_text: str) -> str | None:
    """The ``headline`` of the model's reply, read as the models adapter reads it: the JSON object, also when it is
    wrapped in prose or a code fence. ``None`` when there is none to read."""
    for start in (match.start() for match in re.finditer(r"\{", answer_text)):
        try:
            value, _ = json.JSONDecoder().raw_decode(answer_text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(headline := value.get("headline"), str):
            return headline
    return None
