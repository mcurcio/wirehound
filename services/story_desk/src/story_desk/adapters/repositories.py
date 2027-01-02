"""SQLAlchemy repositories and the transaction scope for Story desk: the records (stories, subjects, the placement
log, the judge versions), the held items and when the models last answered. Every rule that lives in SQL is tested on
Postgres only; no fake repeats it."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from itertools import count
from typing import Final, Literal

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, Select, String, Subquery, and_, cast, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink, check_link
from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText, storable
from contracts.ids import Host, ItemId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, Member
from contracts.published import Lead, StoryPicture, Summary
from models.port import Vector
from persistence.ports import Parked, StoredReplies, Trigger, WaitingWork
from persistence.sqlalchemy.audit import restamped
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.stored import rechecked
from persistence.sqlalchemy.upsert import upsert_if_newer
from primitives.fingerprint import Fingerprint
from primitives.result import Err, Ok
from sameness.readings import (
    KnownSubject,
    NewSubject,
    ReportReading,
    StoryDescription,
    StoryReading,
    SubjectChoice,
    SubjectId,
    SubjectName,
    SubjectReading,
)
from sameness.tasks import Verdict
from sameness.version import JudgeVersion, VersionFingerprint, as_json
from story_desk.adapters.finder import FinderSettings, TablesFinder
from story_desk.adapters.tables import (
    SHARED,
    HeldEvidenceRow,
    HeldSightingRow,
    ItemInHandRow,
    JudgeVersionRow,
    KeptVerdictRow,
    MemberRow,
    ModelAnswersRow,
    PlacementRow,
    ReadingVectorRow,
    StoryRow,
    StorySubjectRow,
    SubjectAliasRow,
    SubjectRow,
    VersionInForceRow,
)
from story_desk.domain.attempts import NOBODY_ANSWERED
from story_desk.domain.headline import StoryWords
from story_desk.domain.placement import Founded, ItemRevisionRef, PlacementId, PlacementRecord
from story_desk.domain.story import Story, reading_of
from story_desk.domain.telling import Telling
from story_desk.ports import KeptVerdict, ReadyItem

_LINE: Final = TypeAdapter(CheckedLine)
"""A stored headline is checked again on every read, as a stored summary's sentences are (``Summary``'s own)."""
_LINK: Final = TypeAdapter(CheckedLink)
_VERDICT: Final = TypeAdapter[Verdict](Verdict)

_PAGE: Final = 50
"""Untried items read at once. One is wanted; more are read only past items whose link no longer passes its check."""


def _first_seen() -> Subquery:
    row = HeldSightingRow
    return select(row.item_id, func.min(row.sighted_at).label("at")).group_by(row.item_id).subquery()


def untried_items() -> Select[str, datetime]:
    """Items with both halves held, whose newest revision is in no story and is as good as never tried
    (``ports.HeldItemRepository.next_untried``), each with when it was first seen. ``adapters.metrics`` counts
    them."""
    row, waiting = HeldEvidenceRow, SHARED.waiting_work.c
    first_seen = _first_seen()
    tried_in_vain = and_(
        waiting.reason.in_(NOBODY_ANSWERED),
        ~waiting.lost,
        exists().where(ModelAnswersRow.updated_at > waiting.updated_at),
    )
    subject: ColumnElement[str] = row.item_id + "/" + cast(row.version, String)  # ``ItemRevisionRef.subject``
    return (
        select(row.item_id, first_seen.c.at)
        .join(first_seen, first_seen.c.item_id == row.item_id)
        .where(
            ~exists().where(MemberRow.item_id == row.item_id, MemberRow.revision >= row.version),
            ~exists().where(waiting.subject == subject, ~tried_in_vain),
        )
    )


class SqlHeldItems:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["new", "held"]:
        row = HeldSightingRow
        added = await self._session.execute(
            insert(row)
            .values(
                item_id=sighting.item_id,
                read_id=sighting.read_id,
                link=sighting.link,
                source_id=sighting.source_id,
                publisher=sighting.publisher,
                title=storable(sighting.title.untrusted_str()),
                excerpt=_stored(sighting.excerpt),
                sighted_at=sighting.sighted_at,
                published_at=sighting.published_at,
            )
            .on_conflict_do_nothing()
            .returning(row.read_id)
        )
        return "held" if added.scalar_one_or_none() is None else "new"

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]:
        written = await upsert_if_newer(
            self._session,
            HeldEvidenceRow(
                item_id=evidence.item_id,
                version=evidence.revision,
                source_titles=[
                    each.model_dump(mode="json") | {"title": _stored(each.title)} for each in evidence.source_titles
                ],
                title=storable(evidence.title.untrusted_str()),
                title_since=evidence.title_since,
                text=storable(evidence.text.untrusted_str()),
                readable=evidence.readable,
                image=evidence.image,
                refuses=list(evidence.refuses),
            ),
        )
        return "newer" if written == "applied" else "stale"

    async def ready(self, item_id: ItemId) -> ReadyItem | None:
        """``story_desk.ports.HeldItemRepository.ready``; the lost check joins the shared ``waiting_work`` table on
        ``ItemRevisionRef.subject``."""
        item = await self.both_halves(item_id)
        if item is None:
            return None
        waiting = SHARED.waiting_work.c
        placed = select(func.max(MemberRow.revision)).where(MemberRow.item_id == item_id).scalar_subquery()
        lost = exists().where(waiting.subject == item.revision.subject, waiting.lost)
        in_a_story, given_up = (await self._session.execute(select(placed, lost))).one()
        if given_up or (in_a_story is not None and in_a_story >= item.evidence.revision):
            return None
        return item

    async def both_halves(self, item_id: ItemId) -> ReadyItem | None:
        """The item as it is held now, placed or not; ``None`` while a half is missing or no longer passes its check."""
        rows = await self._session.scalars(select(HeldSightingRow).where(HeldSightingRow.item_id == item_id))
        read = [rechecked(f"sighting {row.read_id} of item {item_id}", partial(_sighting, row)) for row in rows]
        sightings = [sighting for sighting in read if sighting is not None]
        held = await self._session.scalar(select(HeldEvidenceRow).where(HeldEvidenceRow.item_id == item_id))
        evidence = None if held is None else rechecked(f"evidence of item {item_id}", partial(_evidence, held))
        return ReadyItem.of(sightings, () if evidence is None else (evidence,))

    async def next_untried(self, *, seen_since: datetime | None) -> ReadyItem | None:
        untried = untried_items().subquery()
        ids = select(untried.c.item_id).order_by(untried.c.at.desc(), untried.c.item_id)
        if seen_since is not None:
            ids = ids.where(untried.c.at >= seen_since)
        for start in count(0, _PAGE):
            page = (await self._session.scalars(ids.offset(start).limit(_PAGE))).all()
            for item_id in page:
                if (item := await self.ready(ItemId(item_id))) is not None:
                    return item
            if len(page) < _PAGE:
                return None
        raise AssertionError("count() has no end")

    async def longest_waiting(self, trigger: Trigger, *, seen_since: datetime | None) -> Parked | None:
        held = SHARED.waiting_work.c
        waiting = (
            select(held.subject, held.reason, held.attempts, held.created_at)
            .where(held.trigger == trigger, held.lost.is_(False))
            .order_by(held.updated_at, held.subject)
            .limit(1)
        )
        if seen_since is not None:
            first_seen = _first_seen()
            item_id = func.regexp_replace(held.subject, "/[0-9]+$", "")  # of ``ItemRevisionRef.subject``
            waiting = waiting.join(first_seen, first_seen.c.item_id == item_id).where(first_seen.c.at >= seen_since)
        row = (await self._session.execute(waiting)).one_or_none()
        if row is None:
            return None
        subject, reason, attempts, parked_at = row
        return Parked(subject=subject, reason=reason, trigger=trigger, attempts=attempts, parked_at=parked_at)


class SqlVerdicts:
    """Satisfies ``story_desk.ports.VerdictRepository``: ``kept_verdicts``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def kept(self, revision: ItemRevisionRef) -> KeptVerdict | None:
        row = await self._session.get(KeptVerdictRow, (revision.item_id, revision.revision))
        if row is None:
            return None
        return rechecked(
            f"verdict of item {revision.item_id} revision {revision.revision}",
            lambda: KeptVerdict(
                placement_id=PlacementId(row.placement_id),
                question=Fingerprint(row.question),
                verdict=_VERDICT.validate_python(row.verdict),
            ),
        )

    async def keep(self, revision: ItemRevisionRef, verdict: KeptVerdict) -> None:
        put = insert(KeptVerdictRow).values(
            item_id=revision.item_id,
            revision=revision.revision,
            placement_id=verdict.placement_id,
            question=verdict.question,
            verdict=_VERDICT.dump_python(verdict.verdict, mode="json"),
        )
        said = {name: put.excluded[name] for name in ("placement_id", "question", "verdict")}
        await self._session.execute(
            put.on_conflict_do_update(
                index_elements=[KeptVerdictRow.item_id, KeptVerdictRow.revision], set_=said | restamped(put)
            )
        )

    async def forget(self, item_id: ItemId) -> None:
        await self._session.execute(delete(KeptVerdictRow).where(KeptVerdictRow.item_id == item_id))


class SqlInHand:
    """Satisfies ``story_desk.ports.InHand``: ``item_in_hand``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def left(self) -> str | None:
        return await self._session.scalar(select(ItemInHandRow.subject))

    async def take(self, subject: str) -> None:
        put = insert(ItemInHandRow).values(name="placing", subject=subject)
        await self._session.execute(
            put.on_conflict_do_update(
                index_elements=[ItemInHandRow.name], set_={"subject": put.excluded.subject} | restamped(put)
            )
        )

    async def put_down(self) -> None:
        await self._session.execute(delete(ItemInHandRow))


def _stored(text: UntrustedText | None) -> str | None:
    return None if text is None else storable(text.untrusted_str())


def _sighting(row: HeldSightingRow) -> ItemSeen:
    """Decoded like the event it came as, so the link is checked again."""
    return ItemSeen.model_validate(
        {
            "item_id": row.item_id,
            "read_id": row.read_id,
            "link": row.link,
            "source_id": row.source_id,
            "publisher": row.publisher,
            "title": row.title,
            "excerpt": row.excerpt,
            "sighted_at": row.sighted_at,
            "published_at": row.published_at,
        }
    )


def _evidence(row: HeldEvidenceRow) -> ItemEvidence:
    return ItemEvidence.model_validate(
        {
            "item_id": row.item_id,
            "revision": row.version,
            "source_titles": row.source_titles,
            "title": row.title,
            "title_since": row.title_since,
            "text": row.text,
            "readable": row.readable,
            "image": _picture(row.image),
            "refuses": row.refuses,
        }
    )


def _picture(held: str | None) -> CheckedLink | None:
    """A held picture's link checked again: one that no longer passes (a release can make the check stricter) is read
    back as none, and the rest of the evidence still is."""
    if held is None:
        return None
    match check_link(held):
        case Ok(value=link):
            return link
        case Err():
            return None


class SqlStories:
    """Satisfies ``story_desk.ports.StoryRepository``. ``save`` writes the row over ``over`` (``UPDATE ... WHERE
    revision = over``, or ``INSERT ... ON CONFLICT DO NOTHING``), then the members and subject links that changed."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        held = (
            select(MemberRow.story_id).where(MemberRow.item_id == item_id).order_by(MemberRow.revision.desc()).limit(1)
        )
        story_id = (await self._session.execute(held)).scalar_one_or_none()
        return None if story_id is None else StoryId(story_id)

    async def get(self, story_id: StoryId) -> Story | None:
        # Read afresh each time: the session would hand out the row it knows, which another transaction may have moved.
        held = select(StoryRow).where(StoryRow.story_id == story_id).execution_options(populate_existing=True)
        row = (await self._session.scalars(held)).one_or_none()
        if row is None:
            return None
        about = await self._session.scalars(
            select(StorySubjectRow.subject_id)
            .where(StorySubjectRow.story_id == story_id)
            .order_by(StorySubjectRow.created_at, StorySubjectRow.subject_id)
        )
        subjects = tuple(SubjectId(each) for each in about)
        return rechecked(f"story {story_id}", lambda: _story(row, subjects))

    async def readings(self, story_ids: Sequence[StoryId]) -> tuple[StoryReading, ...]:
        stories = [story for story_id in story_ids if (story := await self.get(story_id)) is not None]
        named = {subject for story in stories for subject in story.subjects}
        names = await _names(self._session, named)
        return tuple(reading_of(story, names) for story in stories)

    async def save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]:
        row, told = StoryRow, story.telling
        values = {
            "version": story.version,
            "revision": story.revision,
            "told_at": story.told_at,
            "follows": story.follows,
            "description": story.description.model_dump(mode="json"),
            "lead_reading": told.reading.model_dump(mode="json"),
            "headline": told.words.headline,
            "summary": None if told.words.summary is None else told.words.summary.model_dump(mode="json"),
            "lead": told.lead.model_dump(mode="json"),
            "pictures": [picture.model_dump(mode="json") for picture in story.pictures],
            "lead_item_id": told.lead_item_id,
            "first_seen": story.first_seen,
            "last_seen": story.last_seen,
        }
        written = await self._session.execute(
            insert(row).values(story_id=story.story_id, **values).on_conflict_do_nothing().returning(row.story_id)
            if over is None
            else update(row)
            .where(row.story_id == story.story_id, row.revision == over)
            .values(**values)
            .returning(row.story_id)
            .execution_options(synchronize_session=False)
        )
        if written.scalar_one_or_none() is None:
            return "moved"
        known = select(MemberRow.item_id, MemberRow.revision).where(MemberRow.story_id == story.story_id)
        held = {row.item_id: row.revision for row in await self._session.execute(known)}
        for member in story.members:
            if held.get(member.item_id) != member.revision:
                await self._put_member(story.story_id, member)
        for subject in story.subjects:  # one row a statement: the audit stamps go with each
            await self._session.execute(
                insert(StorySubjectRow).values(story_id=story.story_id, subject_id=subject).on_conflict_do_nothing()
            )
        return "saved"

    async def _put_member(self, story_id: StoryId, member: Member) -> None:
        put = insert(MemberRow).values(
            story_id=story_id,
            item_id=member.item_id,
            revision=member.revision,
            readable=member.readable,
            source_id=member.source_id,
            publisher=member.publisher,
            link=member.link,
        )
        said = {name: put.excluded[name] for name in ("revision", "readable")}
        await self._session.execute(
            put.on_conflict_do_update(
                index_elements=[MemberRow.story_id, MemberRow.item_id], set_=said | restamped(put)
            )
        )


def _story(row: StoryRow, subjects: tuple[SubjectId, ...]) -> Story:
    return Story(
        story_id=StoryId(row.story_id),
        version=row.version,
        revision=row.revision,
        told_at=row.told_at,
        follows=None if row.follows is None else StoryId(row.follows),
        description=StoryDescription.model_validate(row.description),
        subjects=subjects,
        telling=Telling.restored(
            lead_item_id=ItemId(row.lead_item_id),
            lead=Lead.model_validate(row.lead),
            reading=ReportReading.model_validate(row.lead_reading),
            words=StoryWords(
                headline=_LINE.validate_python(row.headline),
                summary=None if row.summary is None else Summary.model_validate(row.summary),
            ),
        ),
        members=tuple(
            Member(
                item_id=ItemId(member.item_id),
                revision=member.revision,
                readable=member.readable,
                source_id=SourceId(member.source_id),
                publisher=Host(member.publisher),
                link=_LINK.validate_python(member.link),
            )
            for member in row.members
        ),
        first_seen=row.first_seen,
        last_seen=row.last_seen,
        pictures=tuple(StoryPicture.model_validate(each) for each in row.pictures),
    )


async def _names(session: AsyncSession, subject_ids: set[SubjectId]) -> Mapping[SubjectId, SubjectName]:
    if not subject_ids:
        return {}
    held = await session.execute(
        select(SubjectRow.subject_id, SubjectRow.name).where(SubjectRow.subject_id.in_(subject_ids))
    )
    return {SubjectId(subject_id): UntrustedText(name) for subject_id, name in held}


class SqlSubjects:
    """Satisfies ``story_desk.ports.SubjectRepository``. Names and aliases are kept as a reader sees them
    (``checked_line.pruning.readable``)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def readings(self, subject_ids: Sequence[SubjectId]) -> tuple[SubjectReading, ...]:
        if not subject_ids:
            return ()
        names = await _names(self._session, set(subject_ids))
        aliases: dict[SubjectId, list[SubjectName]] = {}
        held = await self._session.execute(
            select(SubjectAliasRow.subject_id, SubjectAliasRow.alias)
            .where(SubjectAliasRow.subject_id.in_(subject_ids))
            .order_by(SubjectAliasRow.created_at, SubjectAliasRow.alias)
        )
        for subject_id, alias in held:
            aliases.setdefault(SubjectId(subject_id), []).append(UntrustedText(alias))
        return tuple(
            SubjectReading(subject_id=subject, name=names[subject], aliases=tuple(aliases.get(subject, ())))
            for subject in dict.fromkeys(subject_ids)
            if subject in names
        )

    async def apply(
        self, choices: Sequence[SubjectChoice], *, under: Fingerprint, new_id: Callable[[], SubjectId]
    ) -> tuple[SubjectId, ...]:
        named: list[SubjectId] = []
        for choice in choices:
            match choice:
                case NewSubject(name=name):
                    subject = new_id()
                    await self._session.execute(
                        insert(SubjectRow).values(subject_id=subject, name=readable(name), named_under=under)
                    )
                case KnownSubject(subject_id=subject, alias=alias):
                    if alias is not None and (said := readable(alias)):
                        await self._session.execute(
                            insert(SubjectAliasRow)
                            .values(subject_id=subject, alias=said, added_under=under)
                            .on_conflict_do_nothing()
                        )
            named.append(subject)
        return tuple(dict.fromkeys(named))


_PLACING: Final = (0x6E65_7773, 1)
"""The advisory lock of :meth:`SqlPlacementLog.one_at_a_time` (PR 2's, moved from the meaning index). Two numbers:
those locks share no key with the ones of one number that the unit of work takes for a subject."""


class SqlPlacementLog:
    """Satisfies ``story_desk.ports.PlacementLog``: ``placements``, insert only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def one_at_a_time(self) -> None:
        """``pg_advisory_xact_lock`` on :data:`_PLACING`."""
        await self._session.execute(select(func.pg_advisory_xact_lock(*_PLACING)))

    async def append(self, record: PlacementRecord) -> Literal["added", "held"]:
        outcome = record.outcome
        founded = isinstance(outcome, Founded)
        added = await self._session.execute(
            insert(PlacementRow)
            .values(
                placement_id=record.placement_id,
                item_id=record.report.item_id,
                revision=record.report.revision,
                outcome="founded" if founded else "joined",
                story_id=outcome.story_id,
                follows=outcome.follows if isinstance(outcome, Founded) else None,
                cause=record.cause,
                judge_prompt=record.judge.prompt,
                judge_model=record.judge.model,
                judge_version=record.version.version,
                guide=record.version.guide,
                example_set=record.version.examples,
                examples_read=list(record.examples_read),
                finder=record.finder.version,
                finder_mark=record.finder.mark,
                offered_stories=[str(story) for story in record.offered.stories],
                offered_subjects=[str(subject) for subject in record.offered.subjects],
                offered_descriptions=list(record.offered.descriptions),
                subjects=[choice.model_dump(mode="json") for choice in record.subjects],
                joined_within=record.joined_within,
            )
            .on_conflict_do_nothing(index_elements=[PlacementRow.placement_id])
            .returning(PlacementRow.placement_id)
        )
        return "held" if added.scalar_one_or_none() is None else "added"

    async def is_empty(self) -> bool:
        return not await self._session.scalar(select(exists().select_from(PlacementRow)))


class SqlJudgeVersions:
    """Satisfies ``story_desk.ports.JudgeVersions``: ``judge_versions`` and ``versions_in_force``, insert only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def archive(self, version: JudgeVersion) -> Literal["added", "held"]:
        evidence = None if version.evidence is None else version.evidence.model_dump(mode="json")
        added = await self._session.execute(
            insert(JudgeVersionRow)
            .values(
                fingerprint=version.fingerprint,
                guide=version.guide.text,
                guide_fingerprint=version.guide.fingerprint,
                examples=as_json(version.examples.pairs),
                examples_fingerprint=version.examples.fingerprint,
                parent=version.parent,
                evidence=evidence,
            )
            .on_conflict_do_nothing()
            .returning(JudgeVersionRow.fingerprint)
        )
        return "held" if added.scalar_one_or_none() is None else "added"

    async def put_in_force(self, version: VersionFingerprint) -> None:
        await self._session.execute(insert(VersionInForceRow).values(fingerprint=version))


class SqlReadingVectors:
    """The reading-vectors cache (``reading_vectors``): by model and reading fingerprint. Not a port: only
    ``adapters.vectors.CachedReadingVectors`` reads and writes it, behind ``sameness.examples.ReadingVectors``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def held(self, model: str, readings: Sequence[Fingerprint]) -> dict[Fingerprint, Vector]:
        row = ReadingVectorRow
        found = await self._session.execute(
            select(row.reading, row.vector).where(row.model == model, row.reading.in_(readings))
        )
        return {Fingerprint(reading): tuple(float(each) for each in vector) for reading, vector in found}

    async def keep(self, model: str, vectors: Mapping[Fingerprint, Vector]) -> None:
        """A row stored meanwhile by another call is left as it is."""
        for reading, vector in vectors.items():  # one row a statement: the audit stamps go with each
            await self._session.execute(
                insert(ReadingVectorRow)
                .values(model=model, reading=reading, vector=list(vector))
                .on_conflict_do_nothing()
            )


class SqlModelAnswers:
    """Satisfies ``story_desk.ports.ModelAnswers``. Both times it compares are the database's."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def note(self) -> None:
        noted = insert(ModelAnswersRow).values(name="placed")
        await self._session.execute(
            noted.on_conflict_do_update(index_elements=[ModelAnswersRow.name], set_=restamped(noted))
        )

    async def since_tried(self, subject: str) -> bool:
        waiting = SHARED.waiting_work.c
        since = exists().where(waiting.subject == subject, ModelAnswersRow.updated_at > waiting.updated_at)
        return bool(await self._session.scalar(select(since)))


class SqlStoryDeskScope:
    """Satisfies ``story_desk.ports.StoryDeskScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int, finder: FinderSettings) -> None:
        self._replies = SqlStoredReplies(session, SHARED)
        self._held = SqlHeldItems(session)
        self._verdicts = SqlVerdicts(session)
        self._in_hand = SqlInHand(session)
        self._stories = SqlStories(session)
        self._subjects = SqlSubjects(session)
        self._placements = SqlPlacementLog(session)
        self._versions = SqlJudgeVersions(session)
        self._finder = TablesFinder(session, finder)
        self._waiting = SqlWaitingWork(session, SHARED, max_attempts=waiting_max_attempts)
        self._answers = SqlModelAnswers(session)
        self._reading_vectors = SqlReadingVectors(session)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def held(self) -> SqlHeldItems:
        return self._held

    @property
    def verdicts(self) -> SqlVerdicts:
        return self._verdicts

    @property
    def in_hand(self) -> SqlInHand:
        return self._in_hand

    @property
    def stories(self) -> SqlStories:
        return self._stories

    @property
    def subjects(self) -> SqlSubjects:
        return self._subjects

    @property
    def placements(self) -> SqlPlacementLog:
        return self._placements

    @property
    def versions(self) -> SqlJudgeVersions:
        return self._versions

    @property
    def finder(self) -> TablesFinder:
        return self._finder

    @property
    def waiting(self) -> WaitingWork:
        return self._waiting

    @property
    def answers(self) -> SqlModelAnswers:
        return self._answers

    @property
    def reading_vectors(self) -> SqlReadingVectors:
        """Not part of ``StoryDeskScope``: the cache behind ``CachedReadingVectors`` only."""
        return self._reading_vectors
