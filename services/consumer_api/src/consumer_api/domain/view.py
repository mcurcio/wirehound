"""The view's record of one story and the feed rule."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from contracts.ids import Host, StoryId
from contracts.internal.events import StoryChanged
from contracts.published import Lead, ReportedBy, ReportedStory, StoryPicture, Summary, Verdict

FEED_LIMIT: Final = 200
"""Entries per feed document (placeholder)."""


@final
@dataclass(frozen=True, slots=True)
class FoldedIn:
    """Another original that reports the story: its link and its publisher."""

    link: CheckedLink
    publisher: Host


@final
@dataclass(frozen=True, slots=True)
class ViewStory:
    story_id: StoryId
    revision: int
    """The story's record counter: a member that joins quietly makes a new one, with no new told version."""
    headline: CheckedLine
    lead: Lead
    first_seen: datetime
    follows: StoryId | None
    summary: Summary | None
    folded_in: tuple[FoldedIn, ...]
    """The other originals that report it, in member order, without the lead's."""
    told_at: datetime
    """When its told version was told: a quiet record (a new revision of the same version) leaves it."""
    pictures: tuple[StoryPicture, ...] = ()
    """In the story's order."""
    earlier: CheckedLine | None = None
    """The headline of the story it follows, as of now: joined in when the feed is read, never kept."""
    verdict: Verdict | None = None
    """The Interest desk's latest verdict, joined in when read; ``None`` until it has judged the story."""


def viewed(story: StoryChanged) -> ViewStory:
    """What the view keeps of a story."""
    return ViewStory(
        story_id=story.story_id,
        revision=story.revision,
        headline=story.headline,
        lead=story.lead,
        first_seen=story.first_seen,
        follows=story.follows,
        summary=story.summary,
        folded_in=tuple(
            FoldedIn(member.link, member.publisher)
            for member in story.members
            if member.item_id != story.lead_item_id and member.link != story.lead.url
        ),
        told_at=story.told_at,
        pictures=story.pictures,
    )


def in_feed(story: ViewStory) -> bool:
    """M1: every story (before M2 rates them). M2 keeps "not for you" out unless the install turns it on."""
    return True


def kept(story: ViewStory) -> bool:
    """Whether the Interest desk kept the story (IN1). A story it has not judged yet is not kept: a reader of kept
    stories meets it once it is."""
    return story.verdict is not None and story.verdict.outcome == "kept"


def reported(story: ViewStory) -> ReportedStory:
    """What a delivering consumer reads of a story (scope ``deliver``)."""
    return ReportedStory(
        story_id=story.story_id,
        revision=story.revision,
        told_at=story.told_at,
        first_seen=story.first_seen,
        headline=story.headline,
        summary=story.summary,
        lead=story.lead,
        reported_by=tuple(ReportedBy(link=other.link, publisher=other.publisher) for other in story.folded_in),
        pictures=story.pictures,
        follows=story.follows,
        verdict=story.verdict,
    )
