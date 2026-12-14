# R1 · Releases

**Delivers:** semantic-release (never release-please) on every merge to `main`: a version when the commits ask for one, on
the one image built in the same run.

**After:** S1. **Beside:** S2, S3, D1. **Packages:** none (repo root only).

## In place already

`.github/workflows/ci.yml` runs every check on each pull request and each push to `main`, and publishes nothing. Its
jobs: `lint` (ruff check and format), `types` (mypy), `imports` (lint-imports), `unit` (`pytest -n 4`, everything but
`tests/e2e`), `pipelines` (`bento lint` and `bento test` with the image read from `pipelines/BENTO_IMAGE`), `e2e`
(`pytest tests/e2e`; on a failure it prints the containers' states and logs) and `image` (build only). Every action is
pinned by commit SHA, Python comes through `uv sync --locked`, and the workflow may only read the repository.

## Owns

`.github/workflows/ci.yml`, `.releaserc.json`, `package.json`, `package-lock.json`, `.nvmrc`, the
`node_modules/` line of `.gitignore`, and `tests/test_release_job.py`.

## Frozen shape of what is left

- `image` job, on `main`: builds the image for `linux/amd64`, starts it once, and pushes it with the tags `sha-<commit>`
  (the full commit id) and `main`. On a pull request the job `image-check` does the same and pushes nothing. They are two
  jobs because only a whole job can be given `packages: write`, and no pull request needs it.
- `release` job: `needs:` every check job and `image`, runs only on a push to `main`,
  `concurrency: { group: release, cancel-in-progress: false }`, `contents: write`, checkout with
  `fetch-depth: 0`, `persist-credentials: false`. Plugins: commit-analyzer, release-notes-generator, github (comments,
  labels and failure issues off). The first two read commits with the `conventionalcommits` preset: the default one does
  not understand `feat!:`, and would release nothing for it.
- The job's output `version` is read from the `v*` tag on the commit, in a step after semantic-release, never from
  semantic-release itself. That pushes the tag before it makes the GitHub Release, and a run after a failure in between
  finds nothing to release and passes. The same step makes the GitHub Release when the tag has none, with the notes that
  GitHub generates (the list of pull requests) in place of semantic-release's, and fails when it cannot. So a run that
  failed is repaired by running it again, its failed jobs or all of them.
- `publish` job after `release`, only when the commit has a version: adds the version as a tag to the image that `image`
  pushed. Nothing is built again, so the release is the very image of `sha-<commit>`. A version that is in the registry
  already stays as it is: running all jobs again builds another image and moves `sha-<commit>`, never the version. The
  image name comes from `GITHUB_REPOSITORY`, so the project name stays in one place.
- New actions pinned by commit SHA like the others; Node from `.nvmrc`.

**The notes are on the GitHub Release; there is no `CHANGELOG.md`.** This page first had the release commit one to `main`.
The branch's ruleset takes changes by pull request only, with an approval, and lets the repository's administrators alone
past it, so the workflow's token cannot push that commit. The tag and the GitHub Release need no push to a branch.

**The default taken: the first release is 1.0.0.** Whether to start from a 0.x tag instead was asked and not answered, so
no 0.x tag is made, and semantic-release starts at 1.0.0 by itself. It reads the whole history for that, so the first push
to `main` with this slice in it makes the release. After it a breaking change makes the next major version.

- A deploy rolls: for a while two versions of a service read one topic. The contract tests hold what that needs (an
  event of the first release is still understood, an unknown field is ignored). Any other change of an
  event is a new event type.

## Green when

1. `actionlint` passes on the workflow.
2. `npx semantic-release --dry-run --no-ci` runs. On the slice's branch, add `--branches <branch>`.
3. `uv run pytest tests/test_release_job.py` passes: the steps that repair a release that stopped half way.
4. The workflow runs green on the slice's pull request. `image`, `release` and `publish` run for the first time on `main`.

## Land

`git add -A -- <owned paths> && git commit -m 'ci: release on merge' -- <owned paths>`
