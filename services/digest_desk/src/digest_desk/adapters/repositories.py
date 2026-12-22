"""SQLAlchemy repositories and the transaction scope for the Digest desk."""

from collections.abc import Collection, Mapping, Sequence
from datetime import date
from functools import partial
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import ItemId
from contracts.internal.events import ArticleDigest, ArticleRendered
from contracts.published import Fact
from digest_desk.adapters.tables import SHARED, AllowanceRow, ArticleRow, ChunkRow
from digest_desk.domain.article import HeldArticle, StoredChunk
from persistence.ports import StoredReplies
from persistence.sqlalchemy.audit import restamped
from persistence.sqlalchemy.repositories import SqlStoredReplies
from persistence.sqlalchemy.stored import rechecked


class SqlArticles:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, item_id: ItemId) -> HeldArticle | None:
        row = await self._session.get(ArticleRow, item_id, populate_existing=True)
        return None if row is None else _held(row)

    async def save(self, article: HeldArticle) -> None:
        row = await self._session.get(ArticleRow, article.item_id)
        if row is None:
            row = ArticleRow(item_id=article.item_id)
            self._session.add(row)
        row.revision = article.revision
        row.read_at = article.read_at
        row.article = article.article.model_dump(mode="json")
        row.due = article.due
        row.attempts = article.attempts
        row.told = None if article.told is None else article.told.model_dump(mode="json")
        await self._session.flush()

    async def due(self, limit: int) -> Sequence[HeldArticle]:
        query = select(ArticleRow).where(ArticleRow.due).order_by(ArticleRow.read_at.desc()).limit(limit)
        rows = (await self._session.execute(query)).scalars()
        return tuple(held for row in rows if (held := _held(row)) is not None)


def _held(row: ArticleRow) -> HeldArticle | None:
    """``None`` when a stricter check now refuses what was stored (logged and counted by ``rechecked``): the item's next
    revision then starts it again."""

    def read() -> HeldArticle:
        return HeldArticle(
            article=ArticleRendered.model_validate(row.article),
            due=row.due,
            attempts=row.attempts,
            told=None if row.told is None else ArticleDigest.model_validate(row.told),
        )

    return rechecked(f"article {row.item_id}", read)


class SqlChunks:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def of(self, item_id: ItemId) -> Mapping[str, StoredChunk]:
        rows = (await self._session.execute(select(ChunkRow).where(ChunkRow.item_id == item_id))).scalars()
        held: dict[str, StoredChunk] = {}
        for row in rows:
            facts = rechecked(f"chunk {row.key}", partial(_facts, row.facts))
            if facts is not None:
                held[row.key] = StoredChunk(row.key, row.made_by, row.verified, facts)
        return held

    async def keep(self, item_id: ItemId, chunks: Collection[StoredChunk]) -> None:
        await self._session.execute(
            delete(ChunkRow).where(ChunkRow.item_id == item_id, ChunkRow.key.not_in([each.key for each in chunks]))
        )
        for each in chunks:
            row = await self._session.get(ChunkRow, (item_id, each.key))
            if row is None:
                row = ChunkRow(item_id=item_id, key=each.key)
                self._session.add(row)
            row.made_by = each.made_by
            row.verified = each.verified
            row.facts = [fact.model_dump(mode="json") for fact in each.facts]
        await self._session.flush()


class SqlAllowance:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def take(self, day: date, limit: int) -> bool:
        first = insert(AllowanceRow).values(day=day, state_calls=1)
        counted = await self._session.execute(
            first.on_conflict_do_update(
                index_elements=[AllowanceRow.day],
                set_={"state_calls": AllowanceRow.state_calls + 1, **restamped(first)},
                where=AllowanceRow.state_calls < limit,
            ).returning(AllowanceRow.day)
        )
        return counted.first() is not None


def _facts(stored: list[dict[str, Any]]) -> tuple[Fact, ...]:
    return tuple(Fact.model_validate(each) for each in stored)


class SqlDigestDeskScope:
    def __init__(self, session: AsyncSession) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._articles = SqlArticles(session)
        self._chunks = SqlChunks(session)
        self._allowance = SqlAllowance(session)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def articles(self) -> SqlArticles:
        return self._articles

    @property
    def chunks(self) -> SqlChunks:
        return self._chunks

    @property
    def allowance(self) -> SqlAllowance:
        return self._allowance
