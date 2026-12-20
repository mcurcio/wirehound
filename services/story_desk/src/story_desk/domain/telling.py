"""What a reader is told of a story, and where it was read: the words, the lead with its picture, and the lead's
reading, all from one revision of one item. Made only by :meth:`Telling.of`, so a picture never comes from another
reading than the words, and a page's preview refusals are honoured in one place; read back from storage only by
:meth:`Telling.restored`."""

from dataclasses import dataclass, replace
from typing import final

from contracts.ids import ItemId
from contracts.internal.events import ItemEvidence, Member
from contracts.published import Lead, PictureCarrier, StoryPicture
from sameness.readings import ReportReading
from story_desk.domain.headline import StoryWords


@final
@dataclass(frozen=True, slots=True)
class Telling:
    """Invariants (held by :meth:`of`): ``lead`` is ``lead_item_id``'s, at the revision ``reading`` and ``words`` were
    made from; ``pictures`` holds that revision's picture, or nothing; ``words.summary`` is ``None`` when that revision
    refuses a summary. Replaced whole, never field by field.

    Built by two constructors only: :meth:`of`, the one that makes a telling, and :meth:`restored`, the one that reads
    a stored one back. Nothing else calls ``Telling(...)``."""

    lead_item_id: ItemId
    lead: Lead
    reading: ReportReading
    """What the sameness judge reads of the lead."""
    words: StoryWords
    pictures: tuple[StoryPicture, ...] = ()
    """The lead revision's preview picture, as the story's one picture (``telling == "lead"``)."""

    @classmethod
    def of(cls, item: Member, evidence: ItemEvidence, reading: ReportReading, words: StoryWords) -> "Telling":
        """The telling of ``item`` at ``evidence``: ``Lead(url=item.link, publisher=item.publisher,
        readable=evidence.readable)``, ``evidence.image`` as its one picture (none when ``"picture" in
        evidence.refuses``), and ``words`` with no summary when ``"summary" in evidence.refuses``.

        ``ValueError`` when ``evidence`` is not ``item``'s own at ``item.revision`` (another item, or another revision):
        a caller can never mix two readings."""
        if (evidence.item_id, evidence.revision) != (item.item_id, item.revision):
            raise ValueError("the evidence is not of the item at its revision")
        lead = Lead(url=item.link, publisher=item.publisher, readable=evidence.readable)
        told = replace(words, summary=None) if "summary" in evidence.refuses else words
        image = None if "picture" in evidence.refuses else evidence.image
        pictures = (
            ()
            if image is None
            else (
                StoryPicture(
                    url=image,
                    carried_by=(PictureCarrier(item_id=item.item_id, publisher=item.publisher, url=image),),
                ),
            )
        )
        return cls(lead_item_id=item.item_id, lead=lead, reading=reading, words=told, pictures=pictures)

    @classmethod
    def restored(
        cls,
        *,
        lead_item_id: ItemId,
        lead: Lead,
        reading: ReportReading,
        words: StoryWords,
        pictures: tuple[StoryPicture, ...] = (),
    ) -> "Telling":
        """A telling read back from storage, as :meth:`of` made it when it was saved.

        It cannot check the invariants again: what it was made of (the evidence of the lead's revision) is not kept,
        since a held item keeps only its newest evidence. A stored telling is the one :meth:`of` made, saved whole."""
        return cls(lead_item_id=lead_item_id, lead=lead, reading=reading, words=words, pictures=pictures)
