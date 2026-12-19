"""What a page asks not to be shown of it, from the directives it gives."""

import pytest

from contracts.internal.fetch import PreviewRefusal
from fetcher.domain.preview import refusals_of


@pytest.mark.parametrize(
    ("robots", "tdm_reservation", "refused"),
    [
        (["noindex, NoSnippet"], [], ("summary",)),
        (["max-snippet: 0"], [], ("summary",)),
        (["max-snippet:-1", "max-snippet:20"], [], ()),
        (["max-image-preview:none"], [], ("picture",)),
        (["MAX-IMAGE-PREVIEW : None"], [], ("picture",)),
        (["max-image-preview:large", "noindex, nofollow", "none", "snippet"], [], ()),
        (["googlebot: nosnippet"], [], ()),
        (["otherbot: noindex, max-image-preview:none"], [], ()),
        ([], [" 1 "], ("summary",)),
        ([], ["0"], ()),
        ([], ["yes"], ()),
        (["max-image-preview:none, nosnippet", "max-snippet:0"], ["1"], ("summary", "picture")),
        ([], [], ()),
    ],
)
def test_what_a_page_refuses(
    robots: list[str], tdm_reservation: list[str], refused: tuple[PreviewRefusal, ...]
) -> None:
    assert refusals_of(robots, tdm_reservation) == refused
