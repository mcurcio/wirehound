"""What a reader cannot see in a text: which characters those are, and the text without them. Their one home."""

from typing import Final

import emoji
import regex

from checked_line.untrusted import UntrustedText, storable

INVISIBLE: Final = r"\p{Cf}\p{Default_Ignorable_Code_Point}"
"""The characters that draw nothing, unassigned ones included, as the inside of a ``regex`` character set."""

_JOINED: Final = [each for each in emoji.EMOJI_DATA if regex.search(f"[{INVISIBLE}]", each)]
"""Every emoji spelled with an invisible character: a joined family, a red heart, the flag of Wales. A closed list, so
no text can be spelled with what they hold."""

_HIDDEN: Final = regex.compile(rf"(\L<joined>)|[{INVISIBLE}\p{{Co}}]+", joined=_JOINED)

EMOJI_SEQUENCE: Final = regex.compile(r"\L<joined>", joined=_JOINED)

EXCESS_MARKS: Final = regex.compile(r"(?<=[\p{Mn}\p{Me}]{5})[\p{Mn}\p{Me}]+")
"""The marks from the sixth on that are drawn over or under one letter: no script stacks so many, and a pile of them is
drawn over the lines around it."""


def pruned(raw: UntrustedText) -> UntrustedText:
    """``raw`` without what a reader cannot see: default-ignorable, format and private-use characters, and
    :data:`EXCESS_MARKS`. An emoji spelled with some of them stays whole. White space, line breaks and controls stay,
    for ``check_line`` to judge.

    This also takes the marks that only steer how letters join or run (the zero-width non-joiner of Persian, the
    right-to-left mark); the letters stay."""
    return UntrustedText(EXCESS_MARKS.sub("", _HIDDEN.sub(lambda found: found[1] or "", raw.untrusted_str())))


def readable(raw: UntrustedText) -> str:
    """What a model is sent of ``raw``, and what a text has to hold to say anything: what can be stored and seen,
    trimmed. A model reads what a person cannot see, so nothing hidden in a text may reach one."""
    return pruned(UntrustedText(storable(raw.untrusted_str()))).untrusted_str().strip()
