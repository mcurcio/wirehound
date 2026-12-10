# R1 · CI and releases

**Delivers:** the full gate on every pull request, and a release on every merge to `main` (semantic-release, never
release-please), with the one image built and tagged in the same run.

**After:** S1 (the gate runs S1's checks and e2e). **Beside:** S2, S3, D1. **Packages:** none (repo root only).

## Owns

`.github/workflows/ci.yml`, `.releaserc.json`, `package.json`, `package-lock.json`, `.nvmrc`.

## Frozen shape

- Jobs, all on `pull_request` and `push` to `main`: `lint` (ruff check and format), `types` (mypy),
  `imports` (lint-imports), `unit` (`pytest -n 4`, everything but `tests/e2e`), `pipelines` (`bento lint` and
  `bento test` with the image read from `pipelines/BENTO_IMAGE`), `e2e` (`pytest tests/e2e`, its own leg),
  `image` (build the image; on `main` push it with `sha-<commit>` and `main` tags).
- `release` job: `needs:` every job above, runs only on a push to `main`,
  `concurrency: { group: release, cancel-in-progress: false }`, `contents: write`, checkout with
  `fetch-depth: 0`, `persist-credentials: false`. Plugins: commit-analyzer, release-notes-generator, changelog
  (`CHANGELOG.md`), git (commits only `CHANGELOG.md` as `chore(release): <version> [skip ci]`), exec (writes
  `version` and `tag` to `GITHUB_OUTPUT`), github (comments, labels and failure issues off).
- `publish` job after `release`: checks out `needs.release.outputs.tag || github.sha` and pushes the image tagged
  with the version. The image name comes from `${{ github.repository }}`, so the project name stays in one place.
- Every action pinned by commit SHA; Python through `uv sync --locked`; Node from `.nvmrc`.
- No 0.x seeding unless the owner asks (the first release is then 1.0.0; ask before the first merge).

## Green when

1. `actionlint` passes on the workflow.
2. `npx semantic-release --dry-run --no-ci` runs once a remote exists (NOT RUN until the repo is on GitHub).
3. The workflow runs green on the first pushed PR.

## Land

`git add -A -- <owned paths> && git commit -m 'ci: run the full gate and release on merge' -- <owned paths>`
