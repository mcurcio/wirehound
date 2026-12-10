"""Persistence ports: the unit of work, its actor, the stored reply and waiting work. No SQLAlchemy here."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NewType, Protocol, final

from contracts.ids import ConsumerName, EventId
from contracts.protocol import LogicalTopic, RenderedReply, ServiceName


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
    """The operator command's name (``"migrate"``, ``"request-replay"``)."""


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
    """Work a domain failure left behind, resumed by a named trigger; bounded (past the bound: lost, counted)."""

    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        """Park or re-park ``subject``; ``"lost"`` once its attempts reach the bound (the row is kept, marked lost)."""
        ...

    async def due(self, trigger: Trigger) -> Sequence[Parked]:
        """Parked work for ``trigger``; each returned row counts one attempt. Its resumed events ride in the
        stored reply of the event that called this (rule 2)."""
        ...

    async def done(self, subject: str) -> None:
        """The work succeeded; remove it."""
        ...


class ReplayAsks(Protocol):
    """A copy holder's pending replay requests (S4): the empty-copy ask and the operator's command."""

    async def pending(self) -> Sequence[tuple[LogicalTopic, Literal["empty-copy", "operator"]]]:
        """Asks not yet sent."""
        ...

    async def request(self, topic: LogicalTopic, reason: Literal["empty-copy", "operator"]) -> None:
        """Record an ask; a second ask for the same topic while one is pending is a no-op."""
        ...

    async def sent(self, topic: LogicalTopic) -> None:
        """The ask rode in a committed reply."""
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
