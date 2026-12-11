# S3 · Sourcing breadth: feeds, article text, source health, the address guard

**Delivers:** the feed sources (Hacker News, TechCrunch, The Verge, Ars Technica, LWN, vendor blogs) in the example
source list, each item's article text, per-source health, and the Fetcher's address guard and limits.

**After:** S1. **Beside:** S2, R1, D1 (disjoint files). **Packages:** `sourcing`, `fetcher`.

## Owns

`services/sourcing/**` and `services/fetcher/**` (S1's files there pass to S3), `examples/sources.yaml`,
`tests/e2e/fixtures/feeds/**`.

Must not touch: `compose.yaml` (S2 owns it after S1; if this slice needs a change there, stop and raise it),
`pyproject.toml` files, `uv.lock` (`feedparser`, `trafilatura`, `selectolax`, `httpx` are pinned).

## Frozen signatures

Introduced (committed as stubs; S1 left them unimplemented):

```python
# fetcher.domain.guard
def is_public_address(address: IPv4Address | IPv6Address) -> bool
# fetcher.ports
class Resolver(Protocol):
    async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]
# fetcher.adapters.http_client
class GuardedPageClient:   # S3 adds the guard to S1's client
    def __init__(self, *, resolver: Resolver, limits: FetchLimits, user_agent: str,
                 refused_cidrs: tuple[str, ...] = ()) -> None
    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]
    async def aclose(self) -> None
class SystemResolver: async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]
# fetcher.adapters.parsers
class FeedparserFeeds: def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]
class TrafilaturaArticles: def extract(self, page: Page) -> Result[PageText, Unparseable]
# fetcher.app.fetch.FetchUseCase: the `feed` and `article` kinds
```

Changed (co-change inside `sourcing`):

```python
# sourcing.ports
class SourceHealth(Protocol):                                                       # added
    async def health(self, source_id: SourceId) -> SourceHealthView                # for /metrics collection
@final @dataclass(frozen=True, slots=True)
class SourceHealthView:                                                             # added
    last_good_read: datetime | None; consecutive_failures: int; refused: Mapping[EntryRefusal, int]
# ReadRepository.record already updates health (S1 writes the read; S3 adds the health columns and the view)
```

## Rules

- The guard runs on the first request and on every redirect hop: resolve, refuse if **any** address is not public
  (or falls in `refused_cidrs`), then connect to a checked address with the original host for TLS and `Host`.
- Size cap enforced while streaming (`too-large`); timeout per fetch; at most `max_redirects`; no cookies, no
  credentials, no `Authorization` ever sent.
- `linked-article` refuses an entry linking back to the source's own host (`aggregator-link`), so a discussion page
  is never an item.

## What S1 leaves to lift or solve

S1 refuses what it cannot do yet. S3 brings these, and lifts each refusal together with what it brings:

- **Feeds and the other link rules:** `_not_read_yet` in `sourcing.adapters.source_file` refuses `feed` sources and the
  link rules `entry` and `linked-article`. `tests/test_source_list.py` checks that the Fetcher can read whatever the
  source list lets through.
- **`FETCHER_REFUSED_CIDRS`:** a validator in `FetcherSettings` refuses every value, because nothing enforces one yet.
- **The README's warning** that private addresses are not refused and that only GitHub Trending pages are read, and the
  "from S3" notes in the Fetcher's docstrings. (`README.md` is D1's file: agree with that slice who takes it out.)

One thing is to solve: **parked work whose source left the list.** A failed fetch waits for the next read of the source
that first showed the item. Once that source is taken off the list no such read comes, so the item stays parked for
good, though another source may still show it.

## Green when

1. Guard conformance with fixture DNS: a private, loopback, link-local, IPv4-mapped IPv6 and a `refused_cidrs`
   address refused on the first hop and on a redirect hop (`RefusedAddress.hop` names it); a name resolving to one
   public and one private address refused; DNS rebinding (public on the check, private on connect) impossible
   because the client connects to the checked address.
2. Each example feed source read from a recorded page: items with the original's link (Hacker News: the linked
   article, never the comments page), and each item's article text as `ItemEvidence`.
3. Source health and Fetcher signals on `/metrics`: last good read and failures per source, refused entries by
   reason, fetches by result kind.
4. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

**Open question, to settle before this slice starts:** the end-to-end tests serve recorded pages from a fixture server
on the compose network, a private address the guard refuses. Making that pass needs either a test-only way past the
guard or a fixture server the guard admits; either loosens a security check, so the maintainer decides.

## Steps

| Step | Packages | Green alone when | After |
|---|---|---|---|
| S3.1 Guard and parsers | `fetcher` | green-when 1; feed and article parsing on recorded pages; Fetcher signals | S1 |
| S3.2 Feed sources and health | `sourcing`, `examples/sources.yaml`, `tests/e2e/fixtures/feeds/**` | green-when 2 (with S3.1 landed) and 3 (health) | S1; its e2e part after S3.1 |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: read feed sources and guard every fetch' -- <owned paths>`
