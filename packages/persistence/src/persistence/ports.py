"""Persistence ports: the unit of work, its actor, the stored reply and waiting work. No SQLAlchemy here."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NewType, Protocol, final

from contracts.ids import ConsumerName, EventId
from contracts.protocol import OutgoingEvent, RenderedReply, ServiceName


@final
@dataclass(frozen=True, slots=True)
class EventCause:
    event_id: EventId


@final
@dataclass(frozen=True, slots=True)
class ConsumerCause:
    consumer: ConsumerName


@final
@dataclass(frozen=True, slots=True)
class CommandCause:
    command: str
    """The operator command's name (``"migrate"``)."""


type Cause = EventCause | ConsumerCause | CommandCause


@final
@dataclass(frozen=True, slots=True)
class Actor:
    """Who changes records in one transaction; ``created_by`` and ``updated_by`` are its :meth:`label`."""

    service: ServiceName
    cause: Cause

    def label(self) -> str:
        """``<service>/event:<id>``, ``<service>/consumer:<name>`` or ``<service>/command:<name>``."""
        match self.cause:
            case EventCause(event_id=event_id):
                return f"{self.service}/event:{event_id}"
            case ConsumerCause(consumer=consumer):
                return f"{self.service}/consumer:{consumer}"
            case CommandCause(command=command):
                return f"{self.service}/command:{command}"


class ReplyAlreadyStored(Exception):
    """A second commit for the same event id: its transaction is rolled back; the caller reads the first reply."""


class StoredReplies(Protocol):
    """Rule 2: one reply per input event id, committed with the work. Only ``events.intake`` uses it."""

    async def get(self, event_id: EventId) -> RenderedReply | None:
        """The reply committed for ``event_id``, byte for byte, or ``None``."""
        ...

    async def put(self, event_id: EventId, reply: RenderedReply) -> None:
        """Insert in the current transaction and flush; raises :class:`ReplyAlreadyStored` on the unique key."""
        ...


type UpsertResult = Literal["applied", "stale"]
"""``upsert_if_newer``'s answer: ``stale`` when the held version is equal or higher (rule 6)."""

Trigger = NewType("Trigger", str)
"""An event a service always sees, which resumes parked work (each service's ``domain`` builds its triggers)."""

type ParkResult = Literal["parked", "lost"]


@final
@dataclass(frozen=True, slots=True)
class Parked:
    """One subject's waiting work. The work itself is re-derived from the owner's records, never stored here."""

    subject: str
    reason: str
    trigger: Trigger
    attempts: int
    parked_at: datetime


class WaitingWork(Protocol):
    """Work a domain failure left behind, resumed by a named trigger; bounded (past the bound: lost, counted).

    What counts an attempt: each resuming by :meth:`due`, for work that is done again in the same transaction; or each
    :meth:`failed`, for work picked with :meth:`oldest` and done outside one, where only the failure's kind says
    whether it was an attempt."""

    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        """Park or re-park ``subject``; ``"lost"`` once its attempts reach the bound (the row is kept, marked lost).
        Counts no attempt, however often; :meth:`oldest` then answers it last."""
        ...

    async def failed(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        """:meth:`park`, and one attempt counted: the first one too, of work that was not parked before."""
        ...

    async def oldest(self, trigger: Trigger) -> Parked | None:
        """The parked work for ``trigger`` that was tried longest ago: parked or failed, whichever came last. Reads
        only and counts nothing, so two callers at once get the same one."""
        ...

    async def due(self, trigger: Trigger) -> Sequence[Parked]:
        """Parked work for ``trigger``; each returned row counts one attempt. Its resumed events ride in the
        stored reply of the event that called this (rule 2)."""
        ...

    async def done(self, subject: str) -> None:
        """The work succeeded; remove it."""
        ...


class Outbox(Protocol):
    """Events a service owes but may not send yet: nothing it emits may lack a consumed cause (the hop writes only an
    answer to an event). Filled by work that is not an answer (an operator command) or not due yet; drained, oldest
    first, by a handler of an event that comes on its own (a tick), into that event's reply (rule 2)."""

    async def put(self, events: Sequence[OutgoingEvent]) -> None:
        """Add ``events`` in order; one already held (by its envelope's id) is kept as it is."""
        ...

    async def take(self, limit: int) -> Sequence[OutgoingEvent]:
        """Remove and answer at most ``limit`` events, oldest first. Two transactions at once take different events;
        a transaction that rolls back puts its events back."""
        ...


class TransactionScope(Protocol):
    """What every service's transaction exposes; each service's scope Protocol extends it with its repositories."""

    @property
    def replies(self) -> StoredReplies: ...


class UnitOfWork[S: TransactionScope](Protocol):
    """The one way an app changes its records (interfaces §3)."""

    async def run[T](self, actor: Actor, work: Callable[[S], Awaitable[T]], *, subject: str | None = None) -> T:
        """Run ``work`` in one short transaction and commit. With ``subject``, the transaction first takes a
        transaction-scoped advisory lock on it, so one subject's transactions never interleave (rule 3).

        Never open across an outside call: ``work`` receives repositories only. Raises
        ``primitives.errors.Unavailable`` when the database cannot be reached."""
        ...
