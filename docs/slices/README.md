# M1 slices

M1, the first milestone, reads the first sources and serves the Atom feed. It is built in slices; each page here is one
slice's contract: the exact signatures it introduces or changes, the files it owns, what "green" (done) means, and, for
the tracer, its mutation probes: one-line breaks of the code that a named test has to catch. Whoever builds a slice
reads its page and the modules it names, not the whole milestone. A page is settled before its slice starts. If it turns
out wrong or impossible, stop and say so in an issue or on the pull request: the page is corrected first, then the code.

**The words the pages use:**

| Word | Is |
|---|---|
| item | one web address a source has shown; its id is a hash of the address |
| sighting | one item in one read of one source (`ItemSeen`) |
| evidence | what an item's address says: the title each source gives it and the page's own title and text, as far as they can be read (`ItemEvidence`) |
| revision | counts what an address has said, from 1; one more each time anything it says is different, whatever that means |
| story | one piece of news: the items that tell it (its members), and the headline and link a reader sees |
| lead | the member whose link a story shows |
| to follow | a story that moves on from another one follows it: the next release, the confirmed rumour |
| hop | the pipeline that carries events between Kafka and one service |
| `prepare`, `apply` | a handler's two halves: `prepare` reads and makes the outside call, `apply` writes, in one transaction |
| `Stale` | `apply`'s answer when what `prepare` read has changed: both run again |
| to park | to keep an item that cannot be finished now as waiting work, with the event that resumes it (its trigger) |
| period | the stretch of time in which a source is read once (S3) |
| judge | a question to a language model with a fixed form of answer; the sameness judge decides which story an item belongs to (S2) |

The interfaces are in the repository as compiling code; what is not built yet has bodies that `raise
NotImplementedError`. A page lists the signatures, the module's docstrings carry the invariants. "interfaces §n" and
"tech §n" in the code are sections of two design documents that slice D1 writes; "rule n" is a rule of interfaces §2, the
protocol.

| Slice | What it delivers | Packages | After | Runs beside |
|---|---|---|---|---|
| [S1](S1-tracer.md) | Tracer: a tick to a feed entry, end to end, on real Bento and Kafka (built) | all (the tracer exception) | — | — |
| [S2](S2-meaning.md) | Story desk places items with the sameness judge: model port, judge versions and their bundle, the placement log, the candidate finder, summaries, the feed that shows them, the store eval that measures the desk | `primitives`, `sameness`, `models`, `observability`, `checked_line`, `persistence`, `story_desk`, `consumer_api`, `launcher`; every dependency | S1 | S3, R1, D1 |
| [S3](S3-sourcing-breadth.md) | Feed sources, article text, an age limit, a story for a page that cannot be read, reading a page again | `sourcing`, `fetcher`, one module of `contracts` | S1 | S2, R1, D1 |
| [R1](R1-ci-release.md) | semantic-release with the image (CI's checks are in place) | repo root only | S1 | S2, S3, D1 |
| [S4](S4-recovery.md) | Recover from a backup; stored replies clean up after themselves | `persistence`, each service's settings and one revision, `launcher` | S2, S3 | D1 |
| [D1](D1-docs.md) | README, configuration and operations docs, CONTRIBUTING | docs only | S1 (starts); lands last | S2, S3, R1, S4 |

**Order:** S1 alone; then S2, S3, R1 and D1 together; S4 after S2 and S3 land; D1 lands last and closes M1.

**Why S2 and S3 can start side by side:** no file belongs to both, and all that one needs from the other is in the
contracts already: the source's title and excerpt on a sighting, the revision that says an address says something
different, every title with the revision that brought it, a member's link, a story's summary. S2 alone changes dependencies
(`pyproject.toml`, `uv.lock`) and the compose files; S3 alone changes the end-to-end tests' recorded web and source list. `README.md` is
D1's: a slice that makes a line of it untrue says so on its pull request.

| What both build on | Where it is decided |
|---|---|
| An address's id, and which parameters and fragments are part of it | `checked_line.link` |
| When an address says something different: `ItemEvidence.revision` | `contracts.internal.events`, `sourcing.domain.items.revision_of` |
| Whether an item is the same news as a story, which story it follows, and what a story is about: the judge's alone | `sameness.place` (`SamenessJudge`) |
| A judge version and its fingerprint | `sameness.version` |
| The bundle a judge version is read from and written to | `sameness.bundle` |
| Which graded pairs the judge is shown | `sameness.examples` |
| Placing one item revision, for the service and the store eval alike | `story_desk.app.placing` |
| When a failed placement is an attempt, and why it waits | `story_desk.domain.attempts` |
| A story's id | `story_desk.domain.identity.story_id_of` |
| A story's version | `story_desk.domain.story.next_version` |
| What a receiver does with a field it does not know, and what a new field has to be | `contracts._wire.WireModel` |

**In one checkout:** slices built side by side may share a checkout, so each commits with its paths named:
`git add -A -- <owned paths> && git commit -m '<message>' -- <owned paths>`. After all land, `git status
--porcelain` is empty.

**Checks every slice runs** (changed packages): `uv run ruff check . && uv run ruff format --check .`,
`uv run mypy`, `uv run lint-imports`, `uv run pytest -n 4 <its test paths>`; a slice touching `pipelines/` also runs
`bento lint` and `bento test` (image pinned by digest in `pipelines/BENTO_IMAGE`). CI runs every check on every pull
request.

## After M1: a richer entry

An entry used to be a headline, at most three short lines and bare links. These slices give it the original's preview
picture, a summary as long as the story needs (an opening, then key points, every sentence a checked line), whether the
original was read, and every other report by its publisher; and they let a story whose first article cannot be read
take its words from the first one that can.

| Slice | What it delivers | Packages | After | Runs beside |
|---|---|---|---|---|
| [RS1](RS1-picture-evidence.md) | The page's declared picture and its preview refusals travel with the item's evidence | `fetcher`, `sourcing`, two fields of `contracts` | the interfaces commit | — |
| [RS2](RS2-story-words.md) | The headline judge writes an opening and key points from a longer read; the lead carries its picture; `news.story.changed.v2`, v1 retired | `contracts`, `events`, `story_desk`, the Consumer API's view | RS1 | — |
| [RS3](RS3-first-readable.md) | The lead becomes the first article in the story that can be read | `story_desk` | RS2 | RS4 |
| [RS4](RS4-entry.md) | The Atom entry: picture, opening, key points, where it was read, who else reports it; the docs | `consumer_api`, docs | RS2 | RS3 |

**Defaults these slices set** (each a placeholder, open to change): the headline judge reads 60,000 characters of a
page (`WORDS_CHARACTERS`; the sameness judge keeps 12,000); a summary keeps at most 30 sentences, as a bound against a
model that runs on (`MAX_SUMMARY_SENTENCES`), never a length asked for; each sentence stays a checked line (18 words);
the prompt is `headline.v2.md`; the feed's format is 4.


## After the richer entry: a synthetic story

Each story becomes one account written from every article in it, with every distinct picture of all of them, and
changes only when an article adds, corrects, contradicts or retracts a fact, or shows a new picture; two stories found to
be the same news merge at once. 2.0.0 (this pull request) freezes the contracts and keeps telling from the lead; each
slice after it is a minor release behind a flag, so every release is deployable.

**The rule every slice keeps:** each layer reacts only to the events of the layer below it, in order, and holds its
own record in its own database; Kafka topics are change streams with a stated horizon (owner, 2026-12-20).

| Slice | What it delivers | Release | After | Runs beside |
|---|---|---|---|---|
| [RS5](RS5-evented-foundation.md) | `ticks` and `fetches`, ordered state, the raw layer at `reader="http"` (2.1.0); the outbox and `republish` (2.2.0); no visible change | 2.1.0, 2.2.0 | 2.0.0 | — |
| [RS6](RS6-pictures-and-entry.md) | Pictures from every member, quiet joins through `revision`, the entry with carriers | 2.3.0 | RS5 | RS7, RS9 |
| [RS7](RS7-digests.md) | The Digest desk: verified facts, a model per role, evals in CI | 2.4.0 | RS5 | RS6, RS9 |
| [RS8](RS8-synthesis-and-merges.md) | Ledger, gate, synthesis behind TELLING=synthetic, immediate merges | 2.5.0 | RS6, RS7 | RS9 |
| [RS9](RS9-browser-reader.md) | The browser Reader, switched on per install once its fence is in place | any | RS5 | RS6, RS7, RS8 |

The owner's answers behind this (2026-12-19 and 20): the story is synthetic and changes only when its inputs change
enough; pictures come from all sources; articles are read by a browser of wirehound's own, honouring robots.txt; a
member that repeats what is known joins quietly; each service's database is the record; duplicate stories merge as
soon as they are found to be the same.
