"""Seed cases: labelled pairs shipped in the public repo, so the store eval (and, at M4, a first replay) always has
something to run. All names are invented and all texts the project's own; nothing of anyone's install."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText

type SeedLabel = Literal["same", "follows", "new"]
"""What the second item is to the story of the first: ``same`` joins it; ``follows`` founds a story that follows it;
``new`` founds a story with no link (a new occurrence of a recurring happening is ``new``: domain page, §4)."""


class SeedItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    title: UntrustedText
    text: UntrustedText
    """Empty for an item whose page could not be read."""
    link: CheckedLink


class SeedCase(BaseModel):
    """One pair. ``second.link`` equal to ``first.link`` makes the second the same address's next revision (a releases
    page that moved on); otherwise every link in a seed file is its own."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    first: SeedItem
    second: SeedItem
    label: SeedLabel
    aliases: bool = False
    """The second names a subject of the first only by another name ("Anthropic's CLI" for "Claude Code"): the store
    eval reports these apart, being the finder's hardest."""
