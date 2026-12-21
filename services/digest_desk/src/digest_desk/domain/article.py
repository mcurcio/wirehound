"""What the desk holds of an article (its newest revision, whether a digest is due) and of each chunk it digested, and
the one step that moves an article on: chunks digested, then, once every chunk of the revision is, its digest. Pure."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, final

from contracts.ids import ItemId
from contracts.internal.events import ArticleDigest, ArticleRendered
from contracts.published import Fact, OpenName
from digest_desk.domain.chunks import Chunk, chunked
from models.port import ModelError

MAX_ATTEMPTS: Final = 5
"""Failed digest calls for one revision (a rate limit not counted) before it is parked: no longer due, and no digest
told for it. A newer revision starts again."""
MAX_FACT_NUMBER: Final = 9999
"""``Fact.id`` holds at most four digits."""


@final
@dataclass(frozen=True, slots=True)
class HeldArticle:
    article: ArticleRendered
    """Its newest revision: an older one changes nothing."""
    due: bool
    """Chunks of this revision wait to be digested (a tick takes them)."""
    attempts: int
    """Failed digest calls for this revision, a rate limit not counted."""
    told: ArticleDigest | None
    """The last digest told for this item, of whichever revision."""

    @property
    def item_id(self) -> ItemId:
        return self.article.item_id

    @property
    def revision(self) -> int:
        return self.article.revision

    @property
    def read_at(self) -> datetime:
        return self.article.read_at

    @property
    def parked(self) -> bool:
        return self.attempts >= MAX_ATTEMPTS


@final
@dataclass(frozen=True, slots=True)
class StoredChunk:
    """A chunk's verified facts, their ``passages`` counted within the chunk from 0, each with its own id."""

    key: str
    made_by: str
    facts: tuple[Fact, ...]


def taken(article: ArticleRendered, earlier: HeldArticle | None) -> HeldArticle:
    """``article`` held as its item's newest revision: due, no attempt yet, the last digest kept."""
    return HeldArticle(article=article, due=True, attempts=0, told=None if earlier is None else earlier.told)


def withheld(article: ArticleRendered) -> OpenName | None:
    """Why no fact is taken from ``article``: its preview rules allow no snippet, it could not be read or is gone, or
    it is a teaser. ``None``: its passages are digested."""
    if article.rules.nosnippet or article.rules.max_snippet == 0:
        return "preview-rules"
    if not article.readable or article.state == "withdrawn":
        return "unreadable"
    if article.partial:
        return "partial"
    return None


def pending(article: ArticleRendered, stored: Mapping[str, StoredChunk], made_by: str) -> tuple[Chunk, ...]:
    """The revision's chunks not yet digested by the models now pinned, in reading order."""
    return tuple(
        chunk for chunk in chunked(article.body) if (held := stored.get(chunk.key)) is None or held.made_by != made_by
    )


@final
@dataclass(frozen=True, slots=True)
class Progress:
    held: HeldArticle
    chunks: tuple[StoredChunk, ...]
    """Chunks to keep (add or replace) for the item; every other chunk of it is dropped."""
    told: ArticleDigest | None
    """The digest to tell, once every chunk of the revision is digested."""


def progressed(
    held: HeldArticle,
    stored: Mapping[str, StoredChunk],
    digested: Mapping[str, tuple[Fact, ...]],
    *,
    failure: ModelError | None,
    made_by: str,
) -> Progress:
    """``held`` after chunks of its revision were digested (``digested``: their facts by chunk key, ``passages``
    within the chunk, unplaced) and maybe a call failed. New facts get the smallest numbers no other fact of the
    revision holds, so a fact of an unchanged chunk keeps its id. When nothing of the revision waits any more, its
    digest is told; a withheld article is told at once, with no fact."""
    article = held.article
    if (reason := withheld(article)) is not None:
        return _told(held, (), (), reason=reason, made_by=made_by)
    chunks = chunked(article.body)
    keys = {chunk.key for chunk in chunks}
    kept = {key: each for key, each in stored.items() if key in keys and each.made_by == made_by}
    used = {_number(fact) for each in kept.values() for fact in each.facts}
    for key, facts in digested.items():
        if key in keys:
            kept[key] = StoredChunk(key, made_by, _with_ids(facts, used))
    if all(chunk.key in kept for chunk in chunks):
        first: dict[str, Chunk] = {}
        for chunk in chunks:  # a chunk said twice is told once, where it is first
            first.setdefault(chunk.key, chunk)
        facts = tuple(_placed(fact, chunk) for chunk in first.values() for fact in kept[chunk.key].facts)
        return _told(held, tuple(kept.values()), facts, reason=None, made_by=made_by)
    attempts = held.attempts + (1 if failure is not None and failure != "unavailable" else 0)
    waiting = replace(held, due=attempts < MAX_ATTEMPTS, attempts=attempts)
    return Progress(waiting, tuple(kept.values()), None)


def _told(
    held: HeldArticle,
    chunks: tuple[StoredChunk, ...],
    facts: tuple[Fact, ...],
    *,
    reason: OpenName | None,
    made_by: str,
) -> Progress:
    seq = 1 if held.told is None else held.told.seq + 1
    digest = ArticleDigest(
        item_id=held.item_id, seq=seq, revision=held.revision, facts=facts, withheld=reason, made_by=made_by
    )
    return Progress(replace(held, due=False, attempts=0, told=digest), chunks, digest)


def _number(fact: Fact) -> int:
    return int(fact.id[1:])


def _with_ids(facts: tuple[Fact, ...], used: set[int]) -> tuple[Fact, ...]:
    """Each fact with the smallest free number, which ``used`` then holds; past :data:`MAX_FACT_NUMBER` the rest are
    dropped."""
    numbered: list[Fact] = []
    number = 0
    for fact in facts:
        number += 1
        while number in used:
            number += 1
        if number > MAX_FACT_NUMBER:
            break
        used.add(number)
        numbered.append(fact.model_copy(update={"id": f"f{number}"}))
    return tuple(numbered)


def _placed(fact: Fact, chunk: Chunk) -> Fact:
    """``fact`` with ``passages`` counted in the body, where ``chunk`` now sits."""
    return fact.model_copy(update={"passages": tuple(chunk.places[offset] for offset in fact.passages)})
