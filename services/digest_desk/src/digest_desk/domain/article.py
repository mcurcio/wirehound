"""What the desk holds of an article (its newest revision, whether a digest is due) and of each chunk of it, and the
one step that moves an article on. A chunk is worked in two steps, each one model call and each kept: **state** (the
digest model's facts, checked and numbered) and **verify** (those the verify model finds entailed). A retry of a failed
verify call repeats only that step, never the digest model's, and so does a new verify model. Once every chunk of the
revision is verified by the models now pinned, its digest is told. Pure."""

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
"""Failed model calls for one revision (a rate limit not counted) before it is parked: no longer due, and no digest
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
    """Failed model calls for this revision, a rate limit not counted."""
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
class Makers:
    """The model pinned for each role."""

    digest: str
    verify: str

    @property
    def made_by(self) -> str:
        """Both, as ``ArticleDigest.made_by`` and each stored chunk name them."""
        return f"digest={self.digest};verify={self.verify}"

    def stated(self, made_by: str) -> bool:
        """Whether a chunk stored under ``made_by`` was stated by this digest model, whichever verify model."""
        return made_by.startswith(f"digest={self.digest};verify=")


@final
@dataclass(frozen=True, slots=True)
class StoredChunk:
    """A chunk's facts, their ``passages`` counted within the chunk from 0, each with its own id: verified, or stated
    and waiting to be verified."""

    key: str
    made_by: str
    """The pair pinned when it was stored (:attr:`Makers.made_by`)."""
    verified: bool
    facts: tuple[Fact, ...]


@final
@dataclass(frozen=True, slots=True)
class State:
    """The chunk's next step: the digest model states its facts."""

    chunk: Chunk


@final
@dataclass(frozen=True, slots=True)
class Verify:
    """The chunk's next step: the verify model checks the facts already stated for it."""

    chunk: Chunk
    facts: tuple[Fact, ...]


type Step = State | Verify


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


def steps(article: ArticleRendered, stored: Mapping[str, StoredChunk], makers: Makers) -> tuple[Step, ...]:
    """The next step of each chunk of the revision not yet verified by the models now pinned, once per chunk, in
    reading order: ``Verify`` for a chunk the digest model now pinned stated (a stated chunk with its stated facts, a
    chunk verified under another verify model with the facts that verifier kept), so a new verify model never buys the
    digest model's call again; ``State`` for any other."""
    held = _current(stored, makers)
    found: dict[str, Step] = {}
    for chunk in chunked(article.body):
        each = held.get(chunk.key)
        if chunk.key in found or (each is not None and each.verified):
            continue
        found[chunk.key] = State(chunk) if each is None else Verify(chunk, each.facts)
    return tuple(found.values())


def _current(stored: Mapping[str, StoredChunk], makers: Makers) -> dict[str, StoredChunk]:
    """The stored chunks the digest model now pinned stated, by key; one verified under another verify model counts
    as stated, its kept facts waiting to be verified again."""
    return {
        key: each if not each.verified or each.made_by == makers.made_by else replace(each, verified=False)
        for key, each in stored.items()
        if makers.stated(each.made_by)
    }


@final
@dataclass(frozen=True, slots=True)
class Progress:
    held: HeldArticle
    chunks: tuple[StoredChunk, ...]
    """Chunks to keep (add or replace) for the item; every other chunk of it is dropped."""
    told: ArticleDigest | None
    """The digest to tell, once every chunk of the revision is verified."""


def progressed(
    held: HeldArticle,
    stored: Mapping[str, StoredChunk],
    *,
    stated: Mapping[str, tuple[Fact, ...]],
    verified: Mapping[str, tuple[Fact, ...]],
    failure: ModelError | None,
    makers: Makers,
) -> Progress:
    """``held`` after steps of its revision's chunks (by chunk key, ``passages`` within the chunk: ``stated``, the
    checked facts as stated, unplaced and unnumbered; ``verified``, those of a stored stated chunk that hold) and
    maybe a call that failed. Stated facts get the smallest numbers no other fact of the revision holds, so a fact of an
    unchanged chunk keeps its id; a chunk stated with no fact is verified at once. When every chunk of the revision is
    verified, its digest is told; a withheld article is told at once, with no fact."""
    article = held.article
    made_by = makers.made_by
    if (reason := withheld(article)) is not None:
        return _told(held, (), (), reason=reason, made_by=made_by)
    chunks = chunked(article.body)
    keys = {chunk.key for chunk in chunks}
    kept = {key: each for key, each in _current(stored, makers).items() if key in keys}
    used = {_number(fact) for each in kept.values() for fact in each.facts}
    for key, facts in verified.items():
        if key in keys:
            kept[key] = StoredChunk(key, made_by, verified=True, facts=facts)
    for key, facts in stated.items():
        if key in keys:
            kept[key] = StoredChunk(key, made_by, verified=not facts, facts=_with_ids(facts, used))
    if all(chunk.key in kept and kept[chunk.key].verified for chunk in chunks):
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
