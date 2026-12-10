"""``fetch``: one request, one outside fetch, one parse."""

from collections.abc import Mapping

from contracts.ids import ExtractorName
from contracts.internal.fetch import FetchError, FetchRequest, FetchResult
from fetcher.ports import EntriesParser, PageClient, TextExtractor
from primitives.result import Result


class FetchUseCase:
    def __init__(
        self,
        *,
        client: PageClient,
        feeds: EntriesParser,
        listings: Mapping[ExtractorName, EntriesParser],
        articles: TextExtractor,
        readmes: TextExtractor,
    ) -> None:
        """``listings`` must cover every ``ExtractorName`` (refused at construction otherwise)."""
        raise NotImplementedError

    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        """``readme`` reads ``https://github.com/<owner>/<name>``."""
        raise NotImplementedError
