"""A story's pictures: every member's, folded by address, each with the members that carry it.

The rules (RS6): a member's pictures are left out when its page refuses a picture (``max-image-preview: none``), when
one is an SVG, or when its short side is known to be under 200 px. Two members showing one address are one picture
with two carriers. The order is fixed for each told version (carried by more members first, then the earliest
member's); a quiet member adds a carrier and never moves a picture (:func:`folded` appends, only :func:`ordered`
sorts). At most ``MAX_PICTURES`` pictures and ``MAX_CARRIERS`` carriers each.

Until the browser Reader (RS9) sends each body picture with its size and fingerprint, a member offers one picture: the
preview picture its evidence names, with no size. Folding by fingerprint comes with it."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, final
from urllib.parse import urlsplit, urlunsplit

from checked_line.link import CheckedLink
from contracts.ids import ItemId
from contracts.internal.events import ItemEvidence, Member
from contracts.published import MAX_CARRIERS, MAX_PICTURES, PictureCarrier, StoryPicture

MIN_SHORT_SIDE: Final = 200
"""Pixels: a picture known to be smaller on its short side is an icon, a logo or a thumbnail, not the story's."""


@final
@dataclass(frozen=True, slots=True)
class Offer:
    """One picture a member shows, with what that member says of it."""

    carrier: PictureCarrier
    width: int | None = None
    height: int | None = None


def offered(member: Member, evidence: ItemEvidence) -> tuple[Offer, ...]:
    """What ``member`` shows at ``evidence``: its preview picture, unless its page refuses pictures, the picture is an
    SVG, or it is known to be too small. ``ValueError`` when ``evidence`` is not ``member``'s at its revision."""
    if (evidence.item_id, evidence.revision) != (member.item_id, member.revision):
        raise ValueError("the evidence is not of the member at its revision")
    if evidence.image is None or "picture" in evidence.refuses:
        return ()
    offer = Offer(PictureCarrier(item_id=member.item_id, publisher=member.publisher, url=evidence.image))
    return (offer,) if shown(offer) else ()


def shown(offer: Offer) -> bool:
    """Whether a picture may be a story's: not an SVG, and not known to be under :data:`MIN_SHORT_SIDE`."""
    if urlsplit(offer.carrier.url).path.lower().endswith((".svg", ".svgz")):
        return False
    # One known side under the bound is enough: the short side is no longer than it.
    return all(side is None or side >= MIN_SHORT_SIDE for side in (offer.width, offer.height))


def address_key(url: CheckedLink) -> str:
    """The address two members' pictures are compared by: scheme and host in lower case, no fragment (a checked link
    holds no port or credentials). The path and query stay whole: a CDN tells pictures apart by either."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def folded(pictures: Sequence[StoryPicture], item_id: ItemId, offers: Sequence[Offer]) -> tuple[StoryPicture, ...]:
    """``pictures`` with ``item_id``'s carriers replaced by ``offers``: what a member shows now, at its newest revision.

    A picture another member carries gains a carrier (the earliest stay first; past ``MAX_CARRIERS`` it gains none);
    a picture no story picture has is appended (past ``MAX_PICTURES``, left out). A picture whose last carrier is
    ``item_id`` and which it no longer offers is dropped. No picture moves: only :func:`ordered` sorts."""
    kept: list[StoryPicture] = []
    for picture in pictures:
        carriers = tuple(each for each in picture.carried_by if each.item_id != item_id)
        if carriers:
            kept.append(picture if len(carriers) == len(picture.carried_by) else replace_carriers(picture, carriers))
    for offer in offers:
        key = address_key(offer.carrier.url)
        place = next((i for i, each in enumerate(kept) if key in _keys(each)), None)
        if place is None:
            if len(kept) < MAX_PICTURES:
                kept.append(
                    StoryPicture(
                        url=offer.carrier.url, width=offer.width, height=offer.height, carried_by=(offer.carrier,)
                    )
                )
        elif len(kept[place].carried_by) < MAX_CARRIERS:
            kept[place] = _larger(replace_carriers(kept[place], (*kept[place].carried_by, offer.carrier)), offer)
    return tuple(kept)


def ordered(pictures: Sequence[StoryPicture], members: Sequence[Member]) -> tuple[StoryPicture, ...]:
    """The order a told version fixes: carried by more members first, then by the earliest member that carries it
    (``members`` is the earliest first), then as held."""
    place = {member.item_id: index for index, member in enumerate(members)}
    last = len(place)

    def rank(held: tuple[int, StoryPicture]) -> tuple[int, int, int]:
        index, picture = held
        earliest = min((place.get(each.item_id, last) for each in picture.carried_by), default=last)
        return -len(picture.carried_by), earliest, index

    return tuple(picture for _, picture in sorted(enumerate(pictures), key=rank))


def told_set(pictures: Sequence[StoryPicture]) -> tuple[str, ...]:
    """What of the pictures is told (a change makes a new version): which pictures, by address, in order. Not their
    carriers, which are attribution."""
    return tuple(address_key(picture.url) for picture in pictures)


def replace_carriers(picture: StoryPicture, carriers: tuple[PictureCarrier, ...]) -> StoryPicture:
    """``picture`` carried by ``carriers``; the shown instance stays one of theirs."""
    urls = {address_key(each.url) for each in carriers}
    if address_key(picture.url) in urls:
        return picture.model_copy(update={"carried_by": carriers})
    first = carriers[0]
    return picture.model_copy(update={"carried_by": carriers, "url": first.url, "width": None, "height": None})


def _keys(picture: StoryPicture) -> set[str]:
    return {address_key(picture.url), *(address_key(each.url) for each in picture.carried_by)}


def _larger(picture: StoryPicture, offer: Offer) -> StoryPicture:
    """The shown instance becomes ``offer``'s when it is known to be larger: the largest carrier seen so far."""
    if offer.width is None or offer.height is None:
        return picture
    if (
        picture.width is not None
        and picture.height is not None
        and picture.width * picture.height >= (offer.width * offer.height)
    ):
        return picture
    return picture.model_copy(update={"url": offer.carrier.url, "width": offer.width, "height": offer.height})
