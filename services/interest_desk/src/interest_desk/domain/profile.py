"""A profile's versions: which write may replace which, what a write makes, and which of its changes an install may
gate behind a person's approval (owner, 2026-12-20, D3)."""

from contracts.published import Profile, ProfileChange, ProfileDraft


def replaces(held: Profile | None, draft: ProfileDraft) -> bool:
    """Whether ``draft`` names the version in force (``None`` before the first): else another write came first."""
    return draft.based_on == (None if held is None else held.version)


def written(held: Profile | None, draft: ProfileDraft) -> Profile:
    """The version ``draft`` makes: one more than ``held``'s."""
    return Profile(
        version=1 if held is None else held.version + 1,
        interests=draft.interests,
        mutes=draft.mutes,
        publishers=draft.publishers,
        keep_at=draft.keep_at,
        volume=draft.volume,
    )


def changes(held: Profile | None, draft: ProfileDraft) -> tuple[ProfileChange, ...]:
    """The gated changes ``draft`` makes to ``held``, each named once, in ``ProfileChange``'s order. Before the first
    profile nothing is muted, interesting or avoided and no volume is set, so a first write that sets them says so."""
    mutes = set() if held is None else {mute.id for mute in held.mutes}
    interests = set() if held is None else {interest.id for interest in held.interests}
    avoided = set() if held is None else {lean.host for lean in held.publishers if lean.lean == "avoid"}
    made: list[ProfileChange] = []
    if any(mute.id not in mutes for mute in draft.mutes):
        made.append("mute-added")
    if interests - {interest.id for interest in draft.interests}:
        made.append("interest-removed")
    if any(lean.lean == "avoid" and lean.host not in avoided for lean in draft.publishers):
        made.append("publisher-avoided")
    if held is None or held.volume != draft.volume:
        made.append("volume-changed")
    return tuple(made)
