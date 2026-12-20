"""SQLAlchemy implementations of the shared repositories, bound to one session (one transaction)."""

import json
from collections.abc import Sequence

from psycopg.errors import UniqueViolation
from sqlalchemy import Table, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.catalog import payload_model
from contracts.ids import EventId
from contracts.protocol import Envelope, EventPayload, OutgoingEvent, RenderedReply
from persistence.ports import Parked, ParkResult, ReplyAlreadyStored, Trigger
from persistence.sqlalchemy.audit import restamped
from persistence.sqlalchemy.tables import SharedTables


class SqlStoredReplies:
    """Satisfies ``persistence.ports.StoredReplies``."""

    def __init__(self, session: AsyncSession, tables: SharedTables) -> None:
        self._session = session
        self._table = tables.stored_replies

    async def get(self, event_id: EventId) -> RenderedReply | None:
        held = select(self._table.c.body).where(self._table.c.event_id == event_id)
        body: bytes | None = (await self._session.execute(held)).scalar_one_or_none()
        return None if body is None else RenderedReply(body)

    async def put(self, event_id: EventId, reply: RenderedReply) -> None:
        await self._session.flush()  # the work's own constraint failures are not this insert's
        try:
            await self._session.execute(insert(self._table).values(event_id=event_id, body=reply))
        except IntegrityError as error:
            if isinstance(error.orig, UniqueViolation):
                raise ReplyAlreadyStored(event_id) from error
            raise


class SqlWaitingWork:
    """Satisfies ``persistence.ports.WaitingWork``; ``max_attempts`` is the install's bound."""

    def __init__(self, session: AsyncSession, tables: SharedTables, *, max_attempts: int) -> None:
        if max_attempts < 1:
            raise ValueError("waiting work needs at least one attempt")
        self._session = session
        self._table = tables.waiting_work
        self._max_attempts = max_attempts

    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        return await self._put_back(subject, reason, trigger, counted=0)

    async def failed(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        return await self._put_back(subject, reason, trigger, counted=1)

    async def _put_back(self, subject: str, reason: str, trigger: Trigger, *, counted: int) -> ParkResult:
        held = self._table.c
        parked = insert(self._table).values(
            subject=subject, reason=reason, trigger=trigger, attempts=counted, lost=counted >= self._max_attempts
        )
        written = await self._session.execute(
            parked.on_conflict_do_update(
                index_elements=[held.subject],
                set_={
                    "reason": parked.excluded.reason,
                    "trigger": parked.excluded.trigger,
                    "attempts": func.least(held.attempts + counted, self._max_attempts),
                    "lost": or_(held.lost, held.attempts + counted >= self._max_attempts),
                    **restamped(parked),
                },
            ).returning(held.lost)
        )
        return "lost" if written.scalar_one() else "parked"

    async def oldest(self, trigger: Trigger) -> Parked | None:
        held = self._table.c
        waiting = (
            select(held.subject, held.reason, held.attempts, held.created_at)
            .where(held.trigger == trigger, held.lost.is_(False))
            .order_by(held.updated_at, held.subject)
            .limit(1)
        )
        row = (await self._session.execute(waiting)).one_or_none()
        if row is None:
            return None
        subject, reason, attempts, parked_at = row
        return Parked(subject=subject, reason=reason, trigger=trigger, attempts=attempts, parked_at=parked_at)

    async def due(self, trigger: Trigger) -> Sequence[Parked]:
        held = self._table.c
        # Locked in one order, so two events resuming the same trigger wait for each other instead of deadlocking.
        waiting = (
            select(held.subject)
            .where(held.trigger == trigger, held.lost.is_(False))
            .order_by(held.subject)
            .with_for_update()
        )
        subjects = (await self._session.execute(waiting)).scalars().all()
        resumed = await self._session.execute(
            update(self._table)
            .where(held.subject.in_(subjects))
            .values(
                attempts=func.least(held.attempts + 1, self._max_attempts),
                # Its last attempt ended neither done nor parked again: past the bound, so lost.
                lost=held.attempts >= self._max_attempts,
            )
            .returning(held.subject, held.reason, held.attempts, held.created_at, held.lost)
        )
        return sorted(
            (
                Parked(subject=subject, reason=reason, trigger=trigger, attempts=attempts, parked_at=parked_at)
                for subject, reason, attempts, parked_at, lost in resumed
                if not lost
            ),
            key=lambda parked: (parked.parked_at, parked.subject),
        )

    async def done(self, subject: str) -> None:
        await self._session.execute(delete(self._table).where(self._table.c.subject == subject))


class SqlOutbox:
    """Satisfies ``persistence.ports.Outbox`` on the table ``persistence.sqlalchemy.tables.add_outbox_table`` made."""

    def __init__(self, session: AsyncSession, table: Table) -> None:
        self._session = session
        self._table = table

    async def put(self, events: Sequence[OutgoingEvent]) -> None:
        """One statement per event: the audit hook stamps a single row of values."""
        for event in events:
            row = {"event_id": event.envelope.id, "body": event.model_dump_json().encode()}
            await self._session.execute(
                insert(self._table).values(row).on_conflict_do_nothing(index_elements=["event_id"])
            )

    async def take(self, limit: int) -> Sequence[OutgoingEvent]:
        held = self._table.c
        oldest = select(held.event_id).order_by(held.event_id).limit(limit).with_for_update(skip_locked=True)
        taken = (
            delete(self._table).where(held.event_id.in_(oldest.scalar_subquery())).returning(held.event_id, held.body)
        )
        rows = sorted((await self._session.execute(taken)).all())
        return tuple(outgoing_of(body) for _, body in rows)


def outgoing_of(body: bytes) -> OutgoingEvent:
    """An ``OutgoingEvent`` read back from its JSON, its payload decoded by its type's own model."""
    raw = json.loads(body)
    envelope = raw["envelope"]
    data = payload_model(envelope["type"]).model_validate(envelope["data"])
    return OutgoingEvent(topic=raw["topic"], envelope=Envelope[EventPayload].model_validate({**envelope, "data": data}))
