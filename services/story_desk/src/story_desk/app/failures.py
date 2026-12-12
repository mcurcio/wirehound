"""What becomes of an item revision no judge answered for: it waits, an attempt is counted or not, and past the bound
it is given up (moved from PR 2's ``handlers._wait`` and ``_drop``). The trigger is the next item event of any item
(``headline.ANY_ITEM_EVENT``); the subject is ``ItemRevisionRef.subject``."""

from persistence.ports import Parked, ParkResult
from sameness.tasks import JudgeError
from story_desk.domain.attempts import Stage
from story_desk.ports import ReadyItem, StoryDeskScope


async def put_back(scope: StoryDeskScope, item: ReadyItem, error: JudgeError, stage: Stage) -> ParkResult:
    """``waiting.failed`` when ``attempts.is_attempt`` (with ``answers.since_tried``), else ``waiting.park``, with
    ``attempts.reason_of``. ``lost``: the revision is given up and logged (never its text); ``HeldItemRepository.ready``
    no longer answers it."""
    raise NotImplementedError


async def drop(scope: StoryDeskScope, parked: Parked) -> None:
    """Waiting work with nothing to place: the revision is placed already (``waiting.done``), or it cannot be read any
    more (an attempt counted, so the bound ends it lost)."""
    raise NotImplementedError
