"""``<cli> republish sourcing --layer articles --since <time>``: the raw layer again, from Sourcing's own records.

Each service's database is the record and a topic is a change stream with a horizon (owner, 2026-12-20). A consumer that
starts later than ``articles`` keeps its records gets them from here: each held article is put in the outbox, and the
ticks that follow send it. A replayed record keeps its ``seq``, so a receiver that holds it already drops it."""

from datetime import datetime
from typing import Final

from contracts.ids import ItemId
from events.emitter import Emitter
from persistence.ports import Actor, CommandCause, UnitOfWork
from sourcing.domain.articles import rendered_of
from sourcing.ports import SourcingScope

BATCH: Final = 500
"""Articles read and put in the outbox in one transaction (placeholder)."""

ACTOR: Final = Actor("sourcing", CommandCause("republish"))


async def republish_articles(units: UnitOfWork[SourcingScope], emitter: Emitter, *, since: datetime) -> int:
    """Every item whose evidence changed at or after ``since``, in item order, a batch per transaction; how many."""
    after: ItemId | None = None
    count = 0
    while True:

        async def batch(scope: SourcingScope, after: ItemId | None = after) -> ItemId | None:
            held = await scope.items.held_articles(since=since, after=after, limit=BATCH)
            await scope.outbox.put(
                [
                    emitter.emit_for_command(
                        rendered_of(
                            item_id=each.item.item_id,
                            link=each.item.link,
                            publisher=each.item.publisher,
                            saved=each.evidence,
                            page=None,
                            read_at=each.saved_at,
                        )
                    )
                    for each in held
                ]
            )
            nonlocal count
            count += len(held)
            return held[-1].item.item_id if len(held) == BATCH else None

        after = await units.run(ACTOR, batch)
        if after is None:
            return count
