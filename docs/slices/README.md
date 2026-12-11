# M1 slices

M1, the first milestone, reads the first sources and serves the Atom feed. It is built in slices; each page here is one
slice's contract: the exact signatures it introduces or changes, the files it owns, what "green" (done) means, and, for
the tracer, its mutation probes: one-line breaks of the code that a named test has to catch. Whoever builds a slice
reads its page and the modules it names, not the whole milestone. A page is agreed before its slice starts. If it turns
out wrong or impossible, stop and say so in an issue or on the pull request: the page is corrected first, then the code.

The interfaces are in the repository as compiling code; what is not built yet has bodies that `raise
NotImplementedError`. A page lists the signatures, the module's docstrings carry the invariants. "interfaces §n" and
"tech §n" in the code are sections of two design pages that slice D1 writes; "rule n" is a rule of interfaces §2, the
protocol.

| Slice | What it delivers | Packages | After | Runs beside |
|---|---|---|---|---|
| [S1](S1-tracer.md) | Tracer: a tick to a feed entry, end to end, on real Bento and Kafka (built) | all (the tracer exception) | — | — |
| [S2](S2-meaning.md) | Story desk places by meaning: model port, meaning index, judges, summaries, the feed that shows them, the command that measures the judgement | `models`, `observability`, `checked_line`, `persistence`, `story_desk`, `consumer_api`, `launcher`; every dependency | S1 | S3, R1, D1 |
| [S3](S3-sourcing-breadth.md) | Feed sources, article text, an age limit, a story for a page that cannot be read, reading a page again | `sourcing`, `fetcher`, one module of `contracts` | S1 | S2, R1, D1 |
| [R1](R1-ci-release.md) | semantic-release with the image (CI's checks are in place) | repo root only | S1 | S2, S3, D1 |
| [S4](S4-recovery.md) | Recover from a backup; stored replies clean up after themselves | `persistence`, each service's settings and one revision, `launcher` | S2, S3 | D1 |
| [D1](D1-docs.md) | README, configuration and operations docs, CONTRIBUTING | docs only | S1 (starts); lands last | S2, S3, R1, S4 |

**Order:** S1 alone; then S2, S3, R1 and D1 together; S4 after S2 and S3 land; D1 lands last and closes M1.

**Why S2 and S3 can start side by side:** no file belongs to both, and all that one needs from the other is in the
contracts already: the source's title and excerpt on a sighting, the revision that tells a first text from another one, a
member's link, a story's summary. S2 alone changes dependencies (`pyproject.toml`, `uv.lock`) and the compose files; S3
alone changes the end-to-end tests' recorded web and source list. `README.md` is D1's: a slice that makes a line of it
untrue says so on its pull request.

| What both build on | Where it is decided |
|---|---|
| An address's id, and which parameters and fragments are part of it | `checked_line.link` |
| Which text of an address this is: `ItemEvidence.revision` | `contracts.internal.events`, `sourcing.domain.items.revision_of` |
| A story's id, and a first text told from another one | `story_desk.domain.identity` |
| A story's version | `story_desk.domain.story.next_version` |
| What a receiver does with a field it does not know, and what a new field has to be | `contracts._wire.WireModel` |

**In one checkout:** slices built side by side may share a checkout, so each commits with its paths named:
`git add -A -- <owned paths> && git commit -m '<message>' -- <owned paths>`. After all land, `git status
--porcelain` is empty.

**Checks every slice runs** (changed packages): `uv run ruff check . && uv run ruff format --check .`,
`uv run mypy`, `uv run lint-imports`, `uv run pytest -n 4 <its test paths>`; a slice touching `pipelines/` also runs
`bento lint` and `bento test` (image pinned by digest in `pipelines/BENTO_IMAGE`). CI runs every check on every pull
request.
