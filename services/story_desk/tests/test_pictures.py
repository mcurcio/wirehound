"""A story's pictures, folded from every member (``domain.pictures``), and quiet joins (``domain.story``): a member
that adds no picture and gives no words is a new record of the same told version. Pure rules, no database."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Final

import pytest

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, SourceId
from contracts.internal.events import ItemEvidence, Member
from contracts.internal.fetch import PreviewRefusal
from contracts.published import MAX_CARRIERS, MAX_PICTURES, PictureCarrier, StoryPicture
from primitives.fingerprint import fingerprint_of
from primitives.result import Ok
from sameness.readings import ReportReading, StoryDescription
from story_desk.domain.headline import StoryWords
from story_desk.domain.pictures import Offer, address_key, folded, offered, ordered, shown
from story_desk.domain.story import Story, as_event, found, joined, reread, settled, worth_sending
from story_desk.domain.telling import Telling

NOW: Final = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
LATER: Final = NOW + timedelta(hours=1)


def _line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


def _link(text: str) -> CheckedLink:
    checked = check_link(text)
    assert isinstance(checked, Ok)
    return checked.value


def _member(name: str, *, revision: int = 1, publisher: str = "example.com") -> Member:
    link = _link(f"https://{publisher}/{name}")
    return Member(
        item_id=ItemId(sha256(link.encode()).hexdigest()),
        revision=revision,
        readable=True,
        source_id=SourceId("a-source"),
        publisher=Host(publisher),
        link=link,
    )


def _evidence(item: Member, picture: str | None, refuses: tuple[PreviewRefusal, ...] = ()) -> ItemEvidence:
    return ItemEvidence(
        item_id=item.item_id,
        revision=item.revision,
        source_titles=(),
        title=UntrustedText("A title"),
        title_since=1,
        text=UntrustedText("What it says"),
        readable=True,
        image=None if picture is None else _link(picture),
        refuses=refuses,
    )


def _offers(item: Member, picture: str | None) -> tuple[Offer, ...]:
    return offered(item, _evidence(item, picture))


READING: Final = ReportReading(titles=(UntrustedText("A title"),), text=None, readable=True, seen=NOW)
WORDS: Final = StoryWords(headline=_line("A headline"), summary=None)
DESCRIPTION: Final = StoryDescription(
    subjects=(), happening=UntrustedText("Something happened"), written_under=fingerprint_of(b"a guide")
)
A, B, C = (f"https://cdn.example.com/{name}.jpg" for name in "abc")


def _founded(lead: Member, picture: str | None) -> Story:
    evidence = _evidence(lead, picture)
    telling = Telling.of(lead, evidence, READING, WORDS)
    return found(lead, offered(lead, evidence), telling, DESCRIPTION, (), NOW, None, held=False, now=NOW)


def _join(story: Story, item: Member, picture: str | None, *, now: datetime = LATER) -> Story:
    return settled(story, joined(story, item, _offers(item, picture), (), now, now=now), now=now)


def _urls(story: Story) -> list[str]:
    return [picture.url for picture in story.pictures]


def _carriers(story: Story) -> list[list[str]]:
    return [[carrier.publisher for carrier in picture.carried_by] for picture in story.pictures]


def test_a_member_repeating_what_is_known_joins_quietly() -> None:
    """Criterion 1: one more member and carrier, the same version and told_at, a new revision, and it is sent."""
    story = _founded(_member("lead"), A)
    later = _join(story, _member("again", publisher="example.org"), A)
    assert (later.version, later.told_at) == (story.version, story.told_at)
    assert later.revision > story.revision
    assert (len(later.members), _carriers(later)) == (2, [["example.com", "example.org"]])
    assert worth_sending(story, later)
    sent = as_event(later)
    assert (sent.version, sent.revision, sent.told_at, sent.member_count) == (
        story.version,
        later.revision,
        story.told_at,
        2,
    )


def test_a_member_with_no_picture_joins_quietly_too() -> None:
    story = _founded(_member("lead"), A)
    later = _join(story, _member("plain"), None)
    assert (later.version, later.pictures) == (story.version, story.pictures)
    assert worth_sending(story, later)


def test_two_members_showing_one_address_give_one_picture_with_two_carriers() -> None:
    """Criterion 2, by the normalised address: the host's case and a fragment make no new one."""
    story = _founded(_member("lead"), A)
    later = _join(story, _member("b", publisher="example.org"), "https://CDN.example.com/a.jpg#top")
    assert _urls(later) == [A]
    assert _carriers(later) == [["example.com", "example.org"]]


def test_a_picture_the_story_lacks_is_told_as_a_new_version() -> None:
    story = _founded(_member("lead"), A)
    later = _join(story, _member("b"), B)
    assert (later.version, later.told_at) == (later.revision, LATER)
    assert later.version > story.version
    assert _urls(later) == [A, B]


def test_a_quiet_member_never_moves_a_picture_and_the_next_told_version_reorders() -> None:
    """Criterion 3: order is fixed per told version. B gains a second carrier quietly and stays second; the next told
    version puts it first (carried by more), then by the earliest member that carries each."""
    story = _join(_founded(_member("lead"), A), _member("b"), B)
    quiet = _join(story, _member("c", publisher="example.org"), B, now=LATER + timedelta(minutes=1))
    assert (quiet.version, _urls(quiet)) == (story.version, [A, B])
    told = _join(quiet, _member("d"), C, now=LATER + timedelta(minutes=2))
    assert told.version > quiet.version
    assert _urls(told) == [B, A, C]


def test_a_member_read_again_with_another_picture_moves_its_carrier() -> None:
    """What a member shows now replaces what it showed: a picture it alone carried leaves the story (a told change)."""
    lead, other = _member("lead"), _member("b")
    story = _join(_founded(lead, A), other, B)
    newer = _member("b", revision=2)
    again = settled(story, reread(story, newer, _offers(newer, C), (), now=LATER), now=LATER)
    assert _urls(again) == [A, C]
    assert again.version > story.version


@pytest.mark.parametrize(
    ("picture", "refuses"),
    [
        ("https://cdn.example.com/a.svg", ()),
        ("https://cdn.example.com/a.SVG?w=800", ()),
        (A, ("picture",)),
        (None, ()),
    ],
    ids=["svg", "svg-upper-case", "refused", "none"],
)
def test_a_member_offers_no_picture_it_may_not_show(picture: str | None, refuses: tuple[PreviewRefusal, ...]) -> None:
    item = _member("a")
    assert offered(item, _evidence(item, picture, refuses)) == ()


@pytest.mark.parametrize(
    ("width", "height", "kept"),
    [(None, None, True), (800, 600, True), (800, 199, False), (199, None, False), (200, 200, True)],
)
def test_a_picture_known_to_be_small_is_left_out(width: int | None, height: int | None, *, kept: bool) -> None:
    carrier = PictureCarrier(item_id=_member("a").item_id, publisher=Host("example.com"), url=_link(A))
    assert shown(Offer(carrier, width, height)) is kept


def test_the_shown_instance_is_the_largest_known_carrier() -> None:
    first, second = _member("a"), _member("b", publisher="example.org")
    small = Offer(PictureCarrier(item_id=first.item_id, publisher=first.publisher, url=_link(A)), 400, 300)
    large = Offer(PictureCarrier(item_id=second.item_id, publisher=second.publisher, url=_link(f"{A}?")), 1200, 900)
    (picture,) = folded(folded((), first.item_id, (small,)), second.item_id, (large,))
    assert address_key(picture.url) == address_key(_link(f"{A}?"))
    assert (picture.width, picture.height) == (1200, 900)


def test_a_story_holds_at_most_its_pictures_and_carriers() -> None:
    members = [_member(f"m{n}") for n in range(MAX_PICTURES + 2)]
    pictures: tuple[StoryPicture, ...] = ()
    for number, member in enumerate(members):
        pictures = folded(pictures, member.item_id, _offers(member, f"https://cdn.example.com/{number}.jpg"))
    assert len(pictures) == MAX_PICTURES
    for member in members:
        pictures = folded(pictures, member.item_id, _offers(member, "https://cdn.example.com/0.jpg"))
    assert len(pictures[0].carried_by) == MAX_CARRIERS


def test_the_order_is_by_carriers_then_by_the_earliest_member() -> None:
    first, second, third = _member("a"), _member("b"), _member("c")
    pictures = folded((), first.item_id, _offers(first, A))
    pictures = folded(pictures, second.item_id, _offers(second, B))
    pictures = folded(pictures, third.item_id, _offers(third, B))
    pictures = folded(pictures, third.item_id, (*_offers(third, B), *_offers(third, C)))
    assert [p.url for p in ordered(pictures, (first, second, third))] == [B, A, C]
