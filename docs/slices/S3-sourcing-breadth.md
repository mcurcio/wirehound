# S3 · Sourcing breadth: feeds, articles, and no item that disappears

**Delivers:** feed sources (Hacker News, TechCrunch, The Verge, Ars Technica, LWN, vendor blogs, a project's releases)
beside the list page, each item's article text, and a story for every item, also when its page cannot be read. An archive
does not flood the feed, a missed minute skips no read, and a source that stops working is said in words and numbers.

**After:** S1. **Beside:** S2, R1, D1 (disjoint files).

## Owns

- `services/sourcing/**`, `services/fetcher/**`
- `packages/contracts/src/contracts/internal/fetch.py` (what the two say to each other; no other part of `contracts`)
- `examples/sources.yaml`, `tests/test_source_list.py`
- `tests/e2e/{conftest,web}.py`, `tests/e2e/test_tracer.py`, `tests/e2e/test_feeds.py`,
  `tests/e2e/test_protocol_{a,b,c}.py`, recorded pages under `services/fetcher/tests/fixtures/`

Must not touch: any `pyproject.toml` or `uv.lock` (`feedparser`, `trafilatura`, `selectolax` and `httpx` are there),
`compose.yaml`, `tests/e2e/compose.yaml` (it already gives the recorded web a second host, `news.example.com`),
`packages/persistence/**`: all S2's.

## The rules

**Due** means: no read is recorded for the source's current period. A period starts at each minute since the Unix epoch
that `every_minutes` divides; the read's id is the source and the period's start. `TickHandler` takes the period from the
clock, not from the tick's slot, so a backlog of ticks asks for one read. A source is read at once when it is new, and
after a minute the clock missed.

**Too old is no news.** An entry dated more than the source's `max_age_days` (7) ago is refused `too-old`: counted, and
**not stored as seen**, so another source that brings it up later is the first to show it. An undated entry passes, and
one whose date is in no known form counts as undated. An entry's date is its publish date, else the date it was updated
(a releases feed has only that). The age goes before every other check, the limit on the entries of one read included: a
feed that lists its oldest first still shows its news.

**Which link an item keeps.**

| `link` | The item's link |
|---|---|
| `entry` | the entry's own. An aggregator's text post has no other page, so it keeps that one |
| `headline-link` | the first link in the entry's text that leaves the source's own host, for a source whose entries link to a page of its own about each story. None: refused `aggregator-link` |
| `repo` | the entry's own, when it is a repository's page |

`linked-article` is deleted: with a text post allowed to keep its page, it is `entry`.

**A source's own address is no link.** An empty link, and one to a place in the feed (`#1`), lead to the feed itself,
whose address can be private: a reader's token in its query would go out with every story. The Fetcher resolves links
without that query and gives none for these two; Sourcing refuses, as `no-link`, a link whose host, path and query are
the source's, as listed or as its redirects ended.

**What is read at a link** is told by the address alone: a page `github.com/<owner>/<name>` as a repository's README, any
other as an article, whichever source shows it. One address read in two ways would say something different each time.

**An unreadable page is a story too.** At the first `FetchError`, or a page with no readable text, Sourcing sends
`ItemEvidence` that is not `readable`, with the source's own title (`source_title`), and parks the fetch if it was an
error. A later success is the next revision, with a text; Story desk judges it with its story offered (S2), and a page
that tells the same news joins that story. The Fetcher gives no `title` for an article it cannot read, because that is
often its sign-in wall's; for a fetch error Sourcing has none either.

**When a known address is read again.** `add_sighting` answers `returned`, and the item is fetched, when

- no source's last good read before this one held the item (it was gone, and is back), or
- this source's title for it is not the one it gave last time (`Tool 1.2.304`, then `Tool 1.2.305`, at one address).
  "Last" goes by the time a read is for, not by when it was answered, and a read that gives no title does not count.

`revision_of` (done in S1) notices that the address says something different: its page, or the title the same source gave
it before. It never asks what the difference means, so any renaming is a revision, and Story desk decides whether it is
news. So `Tool 1.2.305` is told also when its page is unchanged, cannot be read, or answers with an error: a `FetchError`
goes through `save_evidence` too, as a page with no title and no text. An address held with a text keeps it.

**A repository's releases** are not in what is read of it: its evidence is its description and its README, and its page
names no release. A repository that trends again because of a new release, with both unchanged, says nothing new, and no
story is made. The project's release feed has them (`https://github.com/<owner>/<name>/releases.atom`, `link: entry`),
and the source-list reference says so; the example list has one.

**One read, one address, one entry.** A change log or a release feed can give all its entries one link. They are one item,
under the first entry's title; the others are refused `repeated`, and counted. Such a feed is not a source for this
version, and the source-list reference says so, with how to see it: `repeated` near the number of entries.

**Waiting work follows the item.** When an item's source has left the list, the source that shows it now takes the item
over, and its parked fetch is resumed in that read.

**A failed read says so:** one WARNING with the source's id and the error's kind. Never the URL, which can be private.

**No address guard.** The Fetcher reads what it is sent to; which addresses it can reach is the operator's network's
decision, and the README says so. There is no setting for it.

**Only `https`.** `check_link` refuses an article served over plain `http`, counted `link-refused`. It is a limit, and the
source-list reference says so.

## Frozen signatures

```python
# contracts.internal.fetch.Entry
headline_link: str | None = None                # added: the first link in the entry's text that leaves the feed's host
# sourcing.domain.sources
type LinkRule = Literal["entry", "headline-link", "repo"]                           # was: entry, linked-article, repo
SourceConfig.max_age_days: PositiveInt = 7                                          # added
def period_of(source: SourceConfig, now: datetime) -> datetime                      # replaces is_due
def read_id_of(source_id: SourceId, period: datetime) -> ReadId                     # unchanged but for what it is given
# sourcing.domain.items
type EntryRefusal = Literal["no-link", "link-refused", "aggregator-link", "not-a-repo", "over-limit", "repeated",
                            "too-old"]
def plan_sightings(source: SourceConfig, entries: Sequence[Entry], *, read_from: Url, now: datetime) -> SightingPlan
                                                                                    # `read_from` and `now` added
def evidence_target(link: CheckedLink) -> ArticleTarget | ReadmeTarget              # `source` removed
# sourcing.ports
SourceList.all(self) -> Sequence[SourceConfig]                                      # replaces `due(slot)`
ItemRepository.add_sighting(self, sighting: ItemSeen) -> Literal["first", "returned", "again", "held"]   # "returned"
ItemRepository.take_over(self, item_id: ItemId, source_id: SourceId) -> None        # added
# sourcing.app.handlers.TickHandler(sources, emitter, clock)                        # `clock` added
#   `Tick.slot` stays what it is, the minute the clock fired for; no rule reads it any more
# fetcher.adapters.parsers.FeedparserFeeds, TrafilaturaArticles                     # implemented
#   an entry's title and excerpt are plain text: markup removed, HTML entities decoded once
```

Deleted: `_not_read_yet` in `sourcing.adapters.source_file`. No new table: `reads` and `sightings` hold everything these
rules ask. Revision `0002` adds an index on `reads`, for "a good read of this source after that one": without it each
entry of each read would cost a walk through every read ever made.

**The end-to-end tests and the clock.** The source list's "never by the clock" interval stops meaning never: the clock
reads each new source once, within its first minute. The tests that need a source's first sight of its items (`tracer`,
protocol a, b and c) keep it: the recorded web answers a source's list page with an error until its test opens it, and
the test first waits for the clock's one read to be recorded as failed. Its period then has its read, so the clock does
not come back, and the test reads the source by name. Protocol test (a) fails the README at the first fetch as before,
but a title-only story now comes of that, so it waits for the evidence that is `readable`. (Its story improves with it
only once Story desk has S2's `first-text`; before that, the later text is held.) Test (c) keeps its six events: three
sightings and three first fetches.

## What S1 left in the Fetcher

1. Starting one page's process while another ends can give up a good page, or end the Fetcher. Two pages are read at a
   time, so this is an ordinary day.
2. If the process that starts the readers is killed while a page is read, that reader runs on, and the Fetcher hangs when
   it is stopped. Its container's stop timeout is what ends it today.
3. A compressing proxy between Sourcing and the Fetcher makes every fetch fail and come again.
4. Pages waiting to be read queue without a limit, each up to the size cap in memory. Past a bound, answer 503.
5. The advice of 1 GB for the Fetcher is not measured: two worst-case pages at once, on Linux, in CI. They are measured
   with every place of leftover 4 taken, because the pages that wait are in the same memory.

Each is closed with a test that was red, or with a measurement that shows it cannot happen.

## Green when

1. Every rule above has its unit test, on the fakes and on Postgres. Two that are easy to miss: an entry refused
   `too-old` by one source becomes a story when another shows it; a failed read in between does not make an item absent.
2. Each feed in `examples/sources.yaml` parsed from a recorded page: links to the originals, dates, plain-text titles and
   excerpts.
3. **Tried live**, once, by hand: each listed source and five of its articles, with the user agent the example ships. The
   pull request has the table: source, entries accepted and refused by reason, articles read and refused by status. A
   source whose articles mostly refuse stays listed only with a comment that says so: its stories are titles.
4. End to end: a recorded feed with an unreadable article gives an entry for it; the page then answers with the same
   news, it is judged with its story offered and joins it, and the entry keeps its id. This runs on the model stub, so
   it proves the wiring, not the judge. The recorded web serves each article with its entry's title, and the stub
   compares every title of a report with every title of a lead, leaving out empty ones. Without either, the item founds
   a second story: with one page for every article, or with a stub that sees only the empty page title of the
   unreadable revision. Protocol tests a, b and c pass, also when the clock ticks between any two of their steps.
5. Signals: reads by source and outcome, entries refused by source and reason (both counters), fetches by kind and
   result. A source that stops is an alert on reads that are not `ok`, and on no reads at all.
6. The five leftovers are closed.
7. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

Mutation probes: store a `too-old` entry as seen (1 goes red); take the period from the tick (1); compare with the last
read rather than the last good one (1); send no evidence on a `FetchError` (4).

## What it costs

- A repository that trends again for a release its README and title do not mention is missed, unless its release feed is
  listed.
- Every title a source edits is a revision, and one more question to Story desk's judge.
- Of several entries with one address in one read, only the first is told. A change in another one is not noticed, and
  when the order changes, so that another title is the first, the address counts as renamed. A page that lists every
  release under the link of one page (`https://www.example.com/`) loses nearly all of them.
- What a source new to a known address calls it is not compared with anything, also when it names a newer version
  (`Tool 1.2.304` from one source, hours later `Tool 1.2.305` from another, for a page that does not change or cannot be
  read). Nothing is told until the address says something different for another reason; then that title is told with it.
- A feed whose dates are in no known form (`Dec 1, 2020`) has no entry that is too old, so all it lists comes in at the
  first read. The source-list reference says so.
- A page of GitHub's own that is named like a repository (`github.com/features/<name>`, `github.com/advisories/<id>`) is
  read as one and refused, so its story is its title.
- The links a private feed gives its own entries are told as they are, a reader's token in them included.
- A page that changes while it stays listed under the same title is not read again until it leaves and returns.
- An entry dated up to a week ago is new to the feed on the day it is first seen, and is shown under that day.
- While the Fetcher is down, each tick asks again for the read that is due. All carry the read's one id, so the first to
  succeed is the only one to fetch.
- A source whose titles change at every read (a counter in them) has each listed page fetched at every read.
- A repository without a README whose first fetch fails keeps the source's title alone. Its description comes with the
  later fetch, but as the title of a page that is not readable, and `revision_of` does not compare those.
- A source that left the list keeps its last good read, so an item that read held never counts as gone, and another
  source that shows it again has it fetched only when it renames it.

## Steps

| Step | Packages | After |
|---|---|---|
| S3.1 Feeds, articles, the leftovers | `fetcher`, `contracts.internal.fetch` | S1 |
| S3.2 Due, age, links, unreadable, returned | `sourcing`, `examples/sources.yaml`, the tests it owns | S1; its end-to-end part after S3.1 |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: read feeds and give every item a story' -- <owned paths>`
