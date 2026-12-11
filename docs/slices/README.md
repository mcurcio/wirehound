# M1 slices

M1, the first milestone, reads the first sources and serves the Atom feed. It is built in slices; each page here is one
slice's contract: the exact signatures it introduces or changes, the files it owns, what "green" (done) means, and, for
the tracer, its mutation probes: one-line breaks of the code that a named test has to catch. Whoever builds a slice
reads its page and the modules it names, not the whole milestone. A page is agreed before its slice starts. If it turns
out wrong or impossible, stop and say so in an issue or on the pull request: the page is corrected first, then the code.

The interfaces are in the repository as compiling code; what is not built yet has bodies that `raise
NotImplementedError`. A page lists the signatures, the module's docstrings carry the invariants. "interfaces §n" and
"tech §n" are sections of two design pages that slice D1 writes; "rule n" is a rule of interfaces §2, the protocol.

| Slice | What it delivers | Packages | After | Runs beside |
|---|---|---|---|---|
| [S1](S1-tracer.md) | Tracer: a tick to a feed entry, end to end, on real Bento and Kafka (built) | all (the tracer exception) | — | — |
| [S2](S2-meaning.md) | Story desk places by meaning: model port, Langfuse tracer, pgvector, judges | `models`, `observability` (one new module), `story_desk` | S1 | S3, R1, D1 |
| [S3](S3-sourcing-breadth.md) | Feed sources, article text, source health, the Fetcher's address guard | `sourcing`, `fetcher` | S1 | S2, R1, D1 |
| [R1](R1-ci-release.md) | semantic-release with the image (CI's checks are in place) | repo root only | S1 | S2, S3, D1 |
| [S4](S4-rebuild.md) | Rebuild: replay requests, the pages that answer them, the empty-copy and operator asks | `events`, `persistence`, `sourcing`, `story_desk`, `consumer_api`, `launcher` | S2, S3 | D1 |
| [D1](D1-docs.md) | README, configuration and operations docs, CONTRIBUTING | docs only | S1 (starts); lands last | S2, S3, R1, S4 |

**Order:** S1 alone; then S2, S3, R1 and D1 together (their owned files are disjoint, including what their checks
write: no slice after S1 touches `pyproject.toml` files or `uv.lock`, every M1 dependency is already pinned); S4
after S2 and S3 land; D1 lands last and closes M1.

**In one checkout:** slices built side by side may share a checkout, so each commits with its paths named:
`git add -A -- <owned paths> && git commit -m '<message>' -- <owned paths>`. After all land, `git status
--porcelain` is empty.

**Checks every slice runs** (changed packages): `uv run ruff check . && uv run ruff format --check .`,
`uv run mypy`, `uv run lint-imports`, `uv run pytest -n 4 <its test paths>`; a slice touching `pipelines/` also runs
`bento lint` and `bento test` (image pinned by digest in `pipelines/BENTO_IMAGE`). CI runs every check on every pull
request.
