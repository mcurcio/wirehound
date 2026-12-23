"""Digest desk's ports: its records (the source of truth, D1): each item's newest article revision with the last
digest told, and the facts of each chunk, stated or verified."""

from collections.abc import Collection, Mapping, Sequence
from typing import Protocol

from contracts.ids import ItemId
from digest_desk.domain.article import HeldArticle, StoredChunk
from persistence.ports import TransactionScope


class ArticleRepository(Protocol):
    async def get(self, item_id: ItemId) -> HeldArticle | None: ...

    async def save(self, article: HeldArticle) -> None:
        """Add or replace."""
        ...

    async def due(self, limit: int) -> Sequence[HeldArticle]:
        """Articles whose chunks wait for a step, the earliest read first, at most ``limit``."""
        ...


class ChunkRepository(Protocol):
    async def of(self, item_id: ItemId) -> Mapping[str, StoredChunk]:
        """The item's stated and verified chunks, by key."""
        ...

    async def keep(self, item_id: ItemId, chunks: Collection[StoredChunk]) -> None:
        """The item's chunks become ``chunks``: each added or replaced, every other dropped."""
        ...


class DigestDeskScope(TransactionScope, Protocol):
    @property
    def articles(self) -> ArticleRepository: ...

    @property
    def chunks(self) -> ChunkRepository: ...
