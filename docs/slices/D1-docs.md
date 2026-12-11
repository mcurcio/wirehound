# D1 · Documentation

**Delivers:** the project documented for any install: what it is, a quickstart, every configuration option, how
the pieces talk, how to operate it. Written for a stranger: no install's names, hosts or setup; placeholders per
RFC 2606/5737 (`example.com`, `192.0.2.0/24`).

**After:** S1 (starts once the environment contract exists). **Beside:** S2, S3, R1, S4. Lands last and closes M1;
a code slice is never failed on a documentation finding.

## Owns

`README.md`, `CONTRIBUTING.md`, `docs/**` except `docs/slices/**`.

## Contents

| File | Holds |
|---|---|
| `README.md` | what it is, status, a quickstart on `compose.yaml`, the configuration index, how to extend (a new source, a new extractor, another model endpoint, another carrier than Bento) |
| `docs/design/interfaces.md` | the interfaces, under the section numbers the code's docstrings cite ("interfaces §n"): §1 shape, §2 protocol and rules, §3 shared packages, §4 topics, §5-§7 contracts, §8 services |
| `docs/design/technology.md` | the technology choices, under the section numbers the docstrings cite ("tech §n"): §2 Bento-first ledger, §3 runtime, §4 delivery, §5 embeddings, §6 feed, §7 repo and tests, §8 sources, §9 a stranger's install only, §10 liveness |
| `docs/configuration.md` | every setting of every service (`*_` environment variables), the source-list format with an example, the consumers file, the pipeline environment |
| `docs/operations.md` | migrations, the liveness signals and what each alert means (tech §10), dead letters, replays and `request-replay`, retention and the costs of a long stall |
| `docs/contracts.md` | the inside events and the published language, with JSON Schema snapshots generated from `contracts` |
| `CONTRIBUTING.md` | how to build, test and propose a change (Conventional Commits) |

## Green when

1. Every environment variable each `*Settings` class declares appears in `docs/configuration.md`, and nothing else
   does (a test compares them).
2. The quickstart runs on a clean checkout (by hand, once, if it needs the outside network: CI then leaves it out).
3. A cold reader given only `README.md` can say what the project does and how to start it.

## Land

`git add -A -- <owned paths> && git commit -m 'docs: document the project for any install' -- <owned paths>`
