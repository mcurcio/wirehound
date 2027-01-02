"""What becomes of an item revision no judge answered for: it waits, an attempt is counted or not, and past the bound
it is given up (moved from PR 2's ``handlers._wait`` and ``_drop``). The trigger is a tick
(``headline.NEXT_TICK``); the subject is ``ItemRevisionRef.subject``."""

import logging
from typing import Final

from persistence.ports import Parked, ParkResult
from sameness.tasks import JudgeError, ModelFailed
from story_desk.domain.attempts import Stage, is_attempt, reason_of
from story_desk.domain.headline import NEXT_TICK
from story_desk.domain.placement import ItemRevisionRef
from story_desk.ports import ReadyItem, StoryDeskScope

_LOG: Final = logging.getLogger(__name__)

_UNFINISHED: Final = "unfinished"
_NOBODY_ANSWERS: Final = ModelFailed("unavailable")


async def put_back(scope: StoryDeskScope, item: ReadyItem, error: JudgeError, stage: Stage) -> ParkResult:
    """``unavailable`` (an outage, a spent limit) says nothing about the item, so nothing is written and its place in
    the order stays: one never tried is still that, so the newest news comes first once the endpoint answers again.

    Else ``waiting.failed`` when ``attempts.is_attempt`` (with ``answers.since_tried``), else ``waiting.park``, with
    ``attempts.reason_of``. ``lost``: the revision is given up and logged (never its text); ``HeldItemRepository.ready``
    no longer answers it."""
    if error == _NOBODY_ANSWERS:
        return "parked"
    revision = item.revision
    reason = reason_of(error, stage)
    attempt = is_attempt(error, others_answered=await scope.answers.since_tried(revision.subject))
    waits = scope.waiting.failed if attempt else scope.waiting.park
    answer = await waits(revision.subject, reason, NEXT_TICK)
    if answer == "lost":
        await _given_up(scope, revision, reason)
    return answer


async def unfinished(scope: StoryDeskScope, subject: str) -> None:
    """The last try of this revision ended without saying how. It waits behind the others, and an attempt is counted
    when another item has been placed since it was last tried: then it is the item, not everything, that fails."""
    waits = scope.waiting.failed if await scope.answers.since_tried(subject) else scope.waiting.park
    _LOG.warning("%s: its last try did not finish", subject)
    if await waits(subject, _UNFINISHED, NEXT_TICK) == "lost":
        await _given_up(scope, ItemRevisionRef.of_subject(subject), _UNFINISHED)


async def drop(scope: StoryDeskScope, parked: Parked) -> None:
    """Waiting work with nothing to place: the revision is placed already (``waiting.done``), or it cannot be read any
    more (an attempt counted, so the bound ends it lost)."""
    revision = ItemRevisionRef.of_subject(parked.subject)
    if await _placed(scope, revision):
        await scope.waiting.done(parked.subject)
    elif await scope.waiting.failed(parked.subject, parked.reason, NEXT_TICK) == "lost":
        await _given_up(scope, revision, parked.reason)


async def _placed(scope: StoryDeskScope, revision: ItemRevisionRef) -> bool:
    """Whether a story holds the item at this revision or a later one."""
    story_id = await scope.stories.story_of_item(revision.item_id)
    story = None if story_id is None else await scope.stories.get(story_id)
    return story is not None and any(
        member.item_id == revision.item_id and member.revision >= revision.revision for member in story.members
    )


async def _given_up(scope: StoryDeskScope, revision: ItemRevisionRef, reason: str) -> None:
    await scope.verdicts.forget(revision.item_id)
    # The reason is of a closed vocabulary (``attempts.reason_of``, ``_UNFINISHED``): no outside text is logged.
    _LOG.warning(
        "item %s revision %d: given up after its last attempt (%s)", revision.item_id, revision.revision, reason
    )
