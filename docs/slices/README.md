# M1 slices

Each page is one slice's frozen contract: the exact signatures it introduces or changes, the files it owns, what
"green" means, and (for the tracer) its mutation probes. An implementer reads one page and the modules it names,
never the whole milestone. A wall in a frozen page is an erratum (`.claude/errata.md`) and a stop, never a local
edit.

The interfaces are committed as compiling code (bodies `raise NotImplementedError`); a page lists the signatures,
the module's docstrings carry the invariants.

| Slice | What it delivers | Packages | After | Runs beside |
|---|---|---|---|---|
| [S1](S1-tracer.md) | Tracer: a tick to a feed entry, end to end, on real Bento and Kafka | all (the tracer exception) | — | — |
| [S2](S2-meaning.md) | Story desk places by meaning: model port, Langfuse tracer, pgvector, judges | `models`, `observability` (one new module), `story_desk` | S1 | S3, R1, D1 |
| [S3](S3-sourcing-breadth.md) | Feed sources, article text, source health, the Fetcher's address guard | `sourcing`, `fetcher` | S1 | S2, R1, D1 |
| [R1](R1-ci-release.md) | CI (the full gate) and semantic-release with the image | repo root only | S1 | S2, S3, D1 |
| [S4](S4-rebuild.md) | Rebuild: replay requests, owners' pages, the empty-copy and operator asks | `events`, `persistence`, `sourcing`, `story_desk`, `consumer_api`, `launcher` | S2, S3 | D1 |
| [D1](D1-docs.md) | README, configuration and operations docs, CONTRIBUTING | docs only | S1 (starts); lands last | S2, S3, R1, S4 |

**Order:** S1 alone; then S2, S3, R1 and D1 together (their owned files are disjoint, including what their checks
write: no slice after S1 touches `pyproject.toml` files or `uv.lock`, every M1 dependency is already pinned); S4
after S2 and S3 land; D1 lands last and closes M1.

**Shared checkout rules:** siblings share one checkout. Each slice commits with its paths named:
`git add -A -- <owned paths> && git commit -m '<message>' -- <owned paths>`. After all land, `git status
--porcelain` is empty.

**Checks every slice runs** (changed packages): `uv run ruff check . && uv run ruff format --check .`,
`uv run mypy`, `uv run lint-imports`, `uv run pytest -n 4 <its test paths>`; a slice touching `pipelines/` also runs
`bento lint` and `bento test` (image pinned by digest in `pipelines/BENTO_IMAGE`, written by S1).
