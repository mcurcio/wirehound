"""What a reader cannot see in a text: which characters those are, and the text without them. Their one home."""

from typing import Final

import emoji
import regex

from checked_line.untrusted import UntrustedText

INVISIBLE: Final = r"\p{Cf}\p{Default_Ignorable_Code_Point}"
"""The characters that draw nothing, unassigned ones included, as the inside of a ``regex`` character set."""

_JOINED: Final = [each for each in emoji.EMOJI_DATA if regex.search(f"[{INVISIBLE}]", each)]
"""Every emoji spelled with an invisible character: a joined family, a red heart, the flag of Wales. A closed list, so
no text can be spelled with what they hold."""

_HIDDEN: Final = regex.compile(rf"(\L<joined>)|[{INVISIBLE}\p{{Co}}]+", joined=_JOINED)

EMOJI_SEQUENCE: Final = regex.compile(r"\L<joined>", joined=_JOINED)


def pruned(raw: UntrustedText) -> UntrustedText:
    """``raw`` without what a reader cannot see: default-ignorable, format and private-use characters. An emoji spelled
    with some of them stays whole. White space, line breaks and controls stay, for ``check_line`` to judge.

    This also takes the marks that only steer how letters join or run (the zero-width non-joiner of Persian, the
    right-to-left mark); the letters stay."""
    return UntrustedText(_HIDDEN.sub(lambda found: found[1] or "", raw.untrusted_str()))
