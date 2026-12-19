# Promotion

An environment is a directory: `apps/<team>/<app>/overlays/<env>/`. The image an environment runs is the `images:` pin in that directory's `kustomization.yaml`. Promoting means copying that pin from one overlay to the next, through a pull request.

```mermaid
sequenceDiagram
  actor Dev as Developer
  participant GH as GitHub Actions (promote.yml)
  participant Repo as main branch
  participant Argo as Argo CD
  Dev->>GH: run "promote" (app, from=dev, to=staging)
  GH->>GH: prepare job (read-only token):<br/>promote.py bumps overlays/staging,<br/>render + kubeconform + kyverno
  GH->>Repo: open-pr job: push branch, open PR
  Dev->>Repo: review and merge PR
  Repo-->>Argo: Argo CD polls main (default every 3 min)
  Argo->>Argo: storefront-podinfo-staging OutOfSync -> sync
```

## Rules

- Only `dev -> staging` and `staging -> prod` are allowed. `scripts/promote.py` refuses `dev -> prod`, reverse promotions and anything else, so prod only ever gets what staging ran.
- The script copies `newTag`, `newName` and `digest` exactly. If dev pins a digest, so will staging.
- Nothing else in the overlay changes. Replica counts, resources and HPA bounds stay per-environment.
- The merge is the deployment. Prod has no extra manual sync step; the review on the PR is the gate. CODEOWNERS on `overlays/prod/` is where a real organisation would require the platform team's approval too.
- The storefront team has a weekend sync window on `*-prod` apps (see `teams/storefront.yaml`). A prod promotion merged on a Saturday waits until Monday 06:00 UTC unless someone syncs it by hand.

## Running it

From GitHub: **Actions -> promote -> Run workflow**, pick the app and the two environments.

Locally:

```bash
make promote APP=storefront/podinfo FROM=dev TO=staging
git diff apps/storefront/podinfo/overlays/staging
```

Exit codes: `0` promoted, `3` nothing to do (target already matches), `2` invalid input.

## Why the workflow has two jobs

The `prepare` job runs the script, downloads Helm charts and runs third-party CLIs to validate the result. It has `contents: read` only. The `open-pr` job has `contents: write` and `pull-requests: write`, but runs nothing except `git` and `gh` on the patch produced by `prepare`. Inputs reach shell steps only through environment variables, never through `${{ }}` inside `run:`.

## Known limitation

CI on the promotion PR does not start on its own. On PR #1, GitHub created the `ci.yml` run in the "action required" state, because the PR was opened by `github-actions[bot]` with `GITHUB_TOKEN`; it only ran after I approved it by hand. That is why `prepare` runs `make validate policy-test` itself before anything is pushed. The cleaner fix is a GitHub App token for the `open-pr` job, so normal CI starts by itself; I did not set one up for a one-person repo. The repository setting "Allow GitHub Actions to create and approve pull requests" must be on for `gh pr create` to work.

## What I did not build

- No automatic promotion (for example Argo CD Image Updater or Kargo watching a registry). Every step is a PR on purpose.
- No automated rollback. Rolling back is a revert PR, which Argo CD syncs like any other change.
- No post-deploy verification gate between staging and prod (smoke tests, SLO checks). In a real pipeline I would add one before allowing `staging -> prod`.
