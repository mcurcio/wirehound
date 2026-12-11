# R1 · Releases

**Delivers:** a release on every merge to `main` (semantic-release, never release-please), with the one image built and
tagged in the same run.

**After:** S1. **Beside:** S2, S3, D1. **Packages:** none (repo root only).

## In place already

`.github/workflows/ci.yml` runs every check on each pull request and each push to `main`, and publishes nothing. Its
jobs: `lint` (ruff check and format), `types` (mypy), `imports` (lint-imports), `unit` (`pytest -n 4`, everything but
`tests/e2e`), `pipelines` (`bento lint` and `bento test` with the image read from `pipelines/BENTO_IMAGE`), `e2e`
(`pytest tests/e2e`; on a failure it prints the containers' states and logs) and `image` (build only). Every action is
pinned by commit SHA, Python comes through `uv sync --locked`, and the workflow may only read the repository.

## Owns

`.github/workflows/ci.yml`, `.releaserc.json`, `package.json`, `package-lock.json`, `.nvmrc`.

## Frozen shape of what is left

- `image` job: on `main` it also pushes the image, with `sha-<commit>` and `main` tags.
- `release` job: `needs:` every check job, runs only on a push to `main`,
  `concurrency: { group: release, cancel-in-progress: false }`, `contents: write`, checkout with
  `fetch-depth: 0`, `persist-credentials: false`. Plugins: commit-analyzer, release-notes-generator, changelog
  (`CHANGELOG.md`), git (commits only `CHANGELOG.md` as `chore(release): <version> [skip ci]`), exec (writes
  `version` and `tag` to `GITHUB_OUTPUT`), github (comments, labels and failure issues off).
- `publish` job after `release`: checks out `needs.release.outputs.tag || github.sha` and pushes the image tagged
  with the version. The image name comes from `${{ github.repository }}`, so the project name stays in one place.
- New actions pinned by commit SHA like the others; Node from `.nvmrc`.

**Open question, to settle before this slice merges:** whether releases start at 1.0.0, which is what semantic-release
does by itself, or from a 0.x tag made first. Without an answer, no 0.x tag is made.

- A deploy rolls: for a while two versions of a service read one topic. The contract tests hold what that needs (an
  event of the first release is still understood, an unknown field is ignored). Any other change of an
  event is a new event type.

## Green when

1. `actionlint` passes on the workflow.
2. `npx semantic-release --dry-run --no-ci` runs.
3. The workflow runs green on the slice's pull request.

## Land

`git add -A -- <owned paths> && git commit -m 'ci: release on merge' -- <owned paths>`
