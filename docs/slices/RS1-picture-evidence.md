# RS1 · The picture travels with the evidence

**Delivers:** every item's evidence carries the preview picture its page declares (`og:image`), as a checked link, and
what the page asks not to be shown of it (its robots preview directives and TDM reservation). Nothing downloads the
picture. Nothing is told to a reader yet: RS2 does that.

**After:** the interfaces commit. **Before:** RS2. **Packages:** `contracts` (two fields, committed), `fetcher`,
`sourcing`.

## Owns

- `services/fetcher/**`, `services/sourcing/**` (tests, fixtures and a new revision `r0003` included)
- `packages/contracts/src/contracts/internal/fetch.py`, and `ItemEvidence` in
  `packages/contracts/src/contracts/internal/events.py` (docstrings only: the fields are committed),
  `packages/contracts/tests/test_events.py` (examples that carry a picture)

Must not touch: `StoryChanged`, `contracts.published`, Story desk, the Consumer API: RS2's and RS4's.

## The rules

**Which picture.** The one the page declares as its own preview: what trafilatura's metadata reads (`og:image`, and its
fallbacks) for an article, `meta[property="og:image"]` for a repository's page. It is made absolute against the page's
final address and handed on as written. Under the rule the title already follows, it is given only when it is known to
be the page's: for an article only when it is `readable` (a sign-in wall's picture is the wall's), for a repository's
page whenever the page is one (its own title says so), README or not.

**What a page refuses** (`PreviewRefusal`): `summary` for robots `nosnippet` or `max-snippet:0`, or `tdm-reservation`
`1`; `picture` for robots `max-image-preview:none`. Read from the page's `<meta name="robots">` and
`<meta name="tdm-reservation">` and from its `X-Robots-Tag` and `tdm-reservation` headers, for every page read, readable
or not. A robots list that names a crawler (`googlebot: nosnippet`) is that crawler's and is skipped. The TDMRep file
(`/.well-known/tdmrep.json`) is not read: that would be a second fetch. Story desk honours the refusals (RS2); the
Fetcher only reports them.

**Sourcing checks the picture like every link:** `check_link`, so `https` to a public host, normalised. A refused one
is dropped (`None`); the text and title stay.

**No revision for a picture.** The picture and the refusals ride with the reading that brought the text: a page that
says the same but names another picture (a CDN's size variant) is no new revision, and nothing is stored or emitted.
When anything else makes a new revision, the picture and the refusals of that reading go with it. A page that can no
longer be read keeps what it had, picture included.

## Frozen signatures

```python
# contracts.internal.fetch (committed)
type PreviewRefusal = Literal["summary", "picture"]
PageResult.image: str | None = None
PageResult.refuses: tuple[PreviewRefusal, ...] = ()
# contracts.internal.events (committed)
ItemEvidence.image: CheckedLink | None = None
ItemEvidence.refuses: tuple[PreviewRefusal, ...] = ()

# fetcher.ports
@final @dataclass(frozen=True, slots=True)
class Page:
    final_url: Url
    content_type: str
    body: bytes
    robots: tuple[str, ...] = ()           # added: each X-Robots-Tag header's value, as sent
    tdm_reservation: tuple[str, ...] = ()  # added: each tdm-reservation header's value, as sent
@final @dataclass(frozen=True, slots=True)
class PageText:
    title: UntrustedText
    text: UntrustedText
    readable: bool
    image: str | None                      # added, no default: every extractor decides
    refuses: tuple[PreviewRefusal, ...]    # added, no default
# fetcher.domain.preview (committed, body to write)
def refusals_of(robots: Sequence[str], tdm_reservation: Sequence[str]) -> tuple[PreviewRefusal, ...]
# fetcher.adapters.http_client: Page(..., robots=<every x-robots-tag value>, tdm_reservation=<every tdm-reservation value>)
# fetcher.adapters.parsers: TrafilaturaArticles.extract, GitHubReadme.extract fill image and refuses (rules above)
# fetcher.app.fetch.FetchUseCase: PageResult(..., image=found.image, refuses=found.refuses)

# sourcing.domain.items
@final @dataclass(frozen=True, slots=True)
class PageSaid:
    title: UntrustedText
    text: UntrustedText
    readable: bool
    image: CheckedLink | None = field(default=None, compare=False)            # added
    refuses: tuple[PreviewRefusal, ...] = field(default=(), compare=False)    # added
    @classmethod
    def of(cls, page: PageResult) -> "PageSaid"   # image: check_link(page.image)'s link, None when refused or absent
# revision_of: unchanged; `page == held.page` no longer sees image or refuses (by the fields' compare=False)
# sourcing.adapters.tables.EvidenceRow: image: Mapped[str | None] (Text); refuses: Mapped[list[str]] (JSONB)
# sourcing.migrations.versions.r0003_evidence_picture: revision "0003"; evidence + image (null), + refuses (not null, '[]')
# sourcing.app.handlers.FetchDueHandler._save: ItemEvidence(..., image=saved.page.image, refuses=saved.page.refuses)
```

A stored picture that no longer passes `check_link` is read back as `None`, as a stored line that no longer passes is
left out elsewhere.

**Fixtures:** `article.html` declares a relative `og:image`, `article_walled.html` an absolute one, and
`github_no_readme.html` GitHub's own; the end-to-end web serves the first two, so RS4's feed test can see the picture.

## Green when (each with the mutation a named test must catch)

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A readable article fixture declaring a relative `og:image` gives `PageResult.image` absolute against the final address; the walled fixture with an `og:image` gives `None` | give the image whatever `readable` is: the walled test fails |
| 2 | A repository page with no README and an `og:image` gives its image; its `readable` is false | gate the README's image on `readable`: the test fails |
| 3 | `refusals_of`: `noindex, NoSnippet` gives `("summary",)`; `max-snippet: 0` gives `("summary",)`; `max-image-preview:none` gives `("picture",)`; `googlebot: nosnippet` gives `()`; tdm `" 1 "` gives `("summary",)`, `0` gives `()`; both kinds give `("summary", "picture")`, each once | drop the crawler-name skip: the `googlebot` case fails |
| 4 | A header-only `X-Robots-Tag: nosnippet` on a fetched article reaches `PageResult.refuses` (through `Page.robots`) | build `Page` without the headers in `http_client`: the test fails |
| 5 | `PageSaid.of`: an `http` or private-host picture gives `image=None` and keeps title and text; an `https` one gives the checked link, also for a page that is not `readable` (a repository with no README) | take the picture only when `page.readable`: the repository case fails (a refused link cannot become a `CheckedLink` at all: the type holds that) |
| 6 | `revision_of`: same title and text with another picture gives `None`; another text with another picture gives the next revision with the new picture | remove `compare=False` from `image`: the first case fails |
| 7 | Postgres: `save_evidence` then a fresh read gives back image and refuses; `r0003` upgrades a database at `r0002` holding evidence, which reads back with no picture and no refusals | do not write `row.image`: the round trip fails |
| 8 | `FetchDueHandler` emits `ItemEvidence` with the saved revision's image and refuses; a fetch error emits none of either | leave `image=` out of the emitted `ItemEvidence`: the handler test fails |

**Checks:** `uv run ruff check . && uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`,
`uv run pytest -n 4 packages/contracts services/fetcher services/sourcing tests/test_interfaces.py`.
