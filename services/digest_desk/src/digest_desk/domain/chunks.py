"""An article's passages in chunks, each digested by itself and known by the hash of its text. Pure.

Where one chunk ends is decided by its own passages (content-defined), never by a passage's place in the article: a
passage added at the top or changed in the middle changes its own chunk, and at most the next one when it moves where
a chunk ends. So a new revision re-digests only the chunks whose text changed, and the facts of the others stay."""

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Final, final

from checked_line.untrusted import UntrustedText
from contracts.published import BodyPart, Passage

MIN_WORDS: Final = 120
"""A chunk ends after a passage whose hash says so only once it holds this many words (placeholder)."""
MAX_WORDS: Final = 500
"""And always once it holds this many, or the passage that would take it past this many starts the next (placeholder):
what one digest call reads at most, with one passage longer than this alone in its chunk."""
_ONE_IN: Final = 3
"""A passage ends its chunk when its hash is a multiple of this (about one passage in three, past ``MIN_WORDS``)."""


@final
@dataclass(frozen=True, slots=True)
class Chunk:
    """Consecutive passages of one revision."""

    key: str
    """The hash of the passages' text: the same text is the same chunk in any revision, at any place."""
    places: tuple[int, ...]
    """Each passage's index in the body (``ArticleRendered.body``, counting every part)."""
    texts: tuple[UntrustedText, ...]


def chunked(body: Sequence[BodyPart]) -> tuple[Chunk, ...]:
    """The body's passages, in reading order, in chunks; pictures are in none."""
    chunks: list[Chunk] = []
    places: list[int] = []
    texts: list[UntrustedText] = []
    words = 0

    def close() -> None:
        nonlocal words
        if places:
            chunks.append(_chunk(places, texts))
        places.clear()
        texts.clear()
        words = 0

    for place, part in enumerate(body):
        if not isinstance(part, Passage):
            continue
        count = len(part.text.untrusted_str().split())
        if places and words + count > MAX_WORDS:
            close()
        places.append(place)
        texts.append(part.text)
        words += count
        if words >= MAX_WORDS or (words >= MIN_WORDS and _ends(part.text)):
            close()
    close()
    return tuple(chunks)


def _ends(text: UntrustedText) -> bool:
    return int.from_bytes(sha256(text.untrusted_str().encode()).digest()[:4]) % _ONE_IN == 0


def _chunk(places: Sequence[int], texts: Sequence[UntrustedText]) -> Chunk:
    hashed = sha256()
    for text in texts:
        said = text.untrusted_str().encode()
        hashed.update(len(said).to_bytes(8))
        hashed.update(said)
    return Chunk(key=hashed.hexdigest(), places=tuple(places), texts=tuple(texts))
