"""Taking up the judge version the install names, once, at start (module page, "What Story desk does at start")."""

from persistence.ports import Actor, CommandCause, UnitOfWork
from sameness.version import JudgeVersion
from story_desk.ports import StoryDeskScope


async def take_up(units: UnitOfWork[StoryDeskScope], version: JudgeVersion) -> None:
    """Archive ``version`` (``held`` when it is there already) and put it in force, in one transaction under the actor
    ``story-desk/command:start``. M4 adds publishing ``GuideInForce`` here."""

    async def take(scope: StoryDeskScope) -> None:
        await scope.versions.archive(version)
        await scope.versions.put_in_force(version.fingerprint)

    await units.run(Actor("story-desk", CommandCause("start")), take)
