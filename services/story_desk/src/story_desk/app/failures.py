"""What becomes of an item revision no judge answered for: it waits, an attempt is counted or not, and past the bound
it is given up (moved from PR 2's ``handlers._wait`` and ``_drop``). The trigger is the next item event of any item
(``headline.ANY_ITEM_EVENT``); the subject is ``ItemRevisionRef.subject``."""

import logging
from typing import Final

from persistence.ports import Parked, ParkResult
from sameness.tasks import JudgeError
from story_desk.domain.attempts import Stage, is_attempt, reason_of
from story_desk.domain.headline import ANY_ITEM_EVENT
from story_desk.domain.placement import ItemRevisionRef
from story_desk.ports import ReadyItem, StoryDeskScope

_LOG: Final = logging.getLogger(__name__)


async def put_back(scope: StoryDeskScope, item: ReadyItem, error: JudgeError, stage: Stage) -> ParkResult:
    """``waiting.failed`` when ``attempts.is_attempt`` (with ``answers.since_tried``), else ``waiting.park``, with
    ``attempts.reason_of``. ``lost``: the revision is given up and logged (never its text); ``HeldItemRepository.ready``
    no longer answers it."""
    revision = item.revision
    reason = reason_of(error, stage)
    attempt = is_attempt(error, others_answered=await scope.answers.since_tried(revision.subject))
    waits = scope.waiting.failed if attempt else scope.waiting.park
    answer = await waits(revision.subject, reason, ANY_ITEM_EVENT)
    if answer == "lost":
        _given_up(revision, reason)
    return answer


async def drop(scope: StoryDeskScope, parked: Parked) -> None:
    """Waiting work with nothing to place: the revision is placed already (``waiting.done``), or it cannot be read any
    more (an attempt counted, so the bound ends it lost)."""
    revision = ItemRevisionRef.of_subject(parked.subject)
    if await _placed(scope, revision):
        await scope.waiting.done(parked.subject)
    elif await scope.waiting.failed(parked.subject, parked.reason, ANY_ITEM_EVENT) == "lost":
        _given_up(revision, parked.reason)


async def _placed(scope: StoryDeskScope, revision: ItemRevisionRef) -> bool:
    """Whether a story holds the item at this revision or a later one."""
    story_id = await scope.stories.story_of_item(revision.item_id)
    story = None if story_id is None else await scope.stories.get(story_id)
    return story is not None and any(
        member.item_id == revision.item_id and member.revision >= revision.revision for member in story.members
    )


def _given_up(revision: ItemRevisionRef, reason: str) -> None:
    # The reason is of the closed vocabulary of ``attempts.reason_of``: no outside text is logged.
    _LOG.warning(
        "item %s revision %d: given up after its last attempt (%s)", revision.item_id, revision.revision, reason
    )
