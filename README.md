# gitops-platform-blueprint

[![ci](https://github.com/Aleem8088/gitops-platform-blueprint/actions/workflows/ci.yml/badge.svg)](https://github.com/Aleem8088/gitops-platform-blueprint/actions/workflows/ci.yml)
[![e2e](https://github.com/Aleem8088/gitops-platform-blueprint/actions/workflows/e2e.yml/badge.svg)](https://github.com/Aleem8088/gitops-platform-blueprint/actions/workflows/e2e.yml)

One Git repo that defines a whole Kubernetes platform, and Argo CD keeps the cluster equal to it. Two `kubectl apply` commands bootstrap it; after that, every change (a new add-on version, a new team, a new image in prod) is a pull request.

![How gitops-platform-blueprint works: animated data flow](docs/img/how-it-works.svg)

[Read the full write-up](docs/blog.md). For sharing, there is also a GIF of the same loop: [docs/img/how-it-works.gif](docs/img/how-it-works.gif).

I built this from scratch as a portfolio project. The "app" is the public [podinfo](https://github.com/stefanprodan/podinfo) image, the teams are made up, and the secret values are demo strings. Everything in it runs end to end on a kind cluster in CI.

## The problem

Clusters that are set up by hand drift. Someone `helm upgrade`s an add-on from a laptop, a team gets a namespace without a quota, a prod deploy happens because a tag moved. I wanted a layout where:

- the platform (Argo CD, ingress, certificates, policy, secrets) is declared and version-pinned in Git,
- a new team gets namespaces with guardrails by adding one small file,
- apps move dev -> staging -> prod by pull request, and only in that order,
- the cluster refuses workloads that break the rules, and CI refuses them earlier.

## Architecture

```mermaid
flowchart TB
  subgraph git["GitHub: this repo (main)"]
    boot["bootstrap/<br/>argocd + root app"]
    cl["clusters/kind/<br/>per-cluster patches"]
    plat["platform/argocd/<br/>projects, add-ons, appsets"]
    teams["teams/*.yaml"]
    apps["apps/team/app/overlays/env"]
  end

  subgraph cluster["Kubernetes cluster"]
    subgraph argocd["argocd namespace"]
      root(["root (app of apps)"])
      addons(["add-on Applications<br/>wave -3"])
      cfg(["config Applications<br/>wave -2"])
      tas(["ApplicationSet teams<br/>git files generator, wave -1"])
      was(["ApplicationSet workloads<br/>git directory generator, wave 0"])
    end
    subgraph addonns["add-on namespaces"]
      ing["ingress-nginx 4.15.1"]
      cm["cert-manager v1.22.0"]
      ms["metrics-server 3.14.0"]
      ky["Kyverno 3.10.0 (app 1.20)"]
      eso["External Secrets 2.15.0"]
    end
    subgraph tenants["team namespaces: storefront-dev/staging/prod, payments-dev/prod"]
      guard["quota, LimitRange,<br/>default-deny NetworkPolicy, RBAC,<br/>Pod Security restricted"]
      pod["podinfo x env<br/>Deployment, HPA, Ingress, ExternalSecret"]
    end
  end

  boot -- "kubectl apply (once)" --> root
  root --> cl --> plat
  root --> addons --> addonns
  root --> cfg
  root --> tas
  root --> was
  tas -- "one app per team file" --> guard
  teams -.-> tas
  was -- "one app per app per env" --> pod
  apps -.-> was
  ky -. "5 ValidatingPolicies" .-> tenants
  eso -. "Secret from ClusterSecretStore" .-> pod
  cm -. "TLS from platform-ca" .-> pod
```

Sync waves decide the order on an empty cluster: AppProjects (-10), Argo CD managing itself (-5), add-ons (-3), add-on configuration such as issuers, secret stores and policies (-2), team namespaces (-1), workloads (0). For a parent to wait on a child Application, Argo CD needs a health check for the `Application` kind, which it dropped in v1.8; I add it back in [bootstrap/argocd/health/application.lua](bootstrap/argocd/health/application.lua).

## What is in it

| Piece | Where | Notes |
|---|---|---|
| Argo CD v3.6.7, self-managed | [bootstrap/argocd](bootstrap/argocd) | upstream install pinned by tag, plus custom health checks (Lua) and RBAC |
| App of apps | [bootstrap/root](bootstrap/root), [clusters/kind](clusters/kind) | root points at one cluster directory |
| AppProjects | [platform/argocd/projects](platform/argocd/projects), team projects from the chart | `platform` (add-ons), `tenancy` (namespaces), `team-<name>` (workloads) |
| Add-ons, Helm charts pinned | [platform/argocd/addons](platform/argocd/addons) | ingress-nginx, cert-manager, metrics-server, Kyverno, External Secrets |
| Kyverno policies + tests | [platform/kyverno-policies](platform/kyverno-policies) | requests/limits, no `latest`, runAsNonRoot, required labels, allowed registries |
| Internal CA | [platform/cert-manager](platform/cert-manager) | self-signed root -> CA cert -> `platform-ca` ClusterIssuer |
| Secrets pattern | [platform/external-secrets](platform/external-secrets), [docs/secrets.md](docs/secrets.md) | ESO with a demo backend; real backends documented |
| Namespaces as a service | [teams](teams), [charts/team-namespaces](charts/team-namespaces), [docs/tenancy.md](docs/tenancy.md) | one file per team |
| Per-environment app config | [apps/storefront/podinfo](apps/storefront/podinfo) | Kustomize base + dev/staging/prod overlays + an HA component |
| Promotion | [scripts/promote.py](scripts/promote.py), [.github/workflows/promote.yml](.github/workflows/promote.yml), [docs/promotion.md](docs/promotion.md) | PR-based, dev -> staging -> prod only |
| CI | [.github/workflows](.github/workflows) | lint, tests, render + schema + policy checks, kind e2e |

### Environments differ where it matters

| | dev | staging | prod |
|---|---|---|---|
| image tag | 7.0.0 | 6.17.0 | 6.17.0 |
| replicas / HPA | 1 / 1-2 | 2 / 2-4 | 3 / 3-10 (scale at 65% CPU) |
| requests (cpu / memory), memory limit | 50m / 64Mi, 128Mi | 100m / 96Mi, 192Mi | 200m / 128Mi, 256Mi |
| PodDisruptionBudget, topology spread | no | yes | yes |
| developers' RBAC | edit | view | view |
| sync | automatic | automatic | automatic, except a weekend freeze window |

Dev is one version ahead of staging on purpose, so there is a real promotion to try.

## Quickstart (kind)

Needs Docker, plus bash and make (Linux, macOS, or WSL on Windows). `make tools` downloads pinned, checksum-verified CLIs into `.tools/` (linux/amd64 only; on other platforms install kind, kubectl, kustomize and helm yourself and put them on `PATH`).

```bash
git clone https://github.com/Aleem8088/gitops-platform-blueprint.git
cd gitops-platform-blueprint
make tools
KEEP_CLUSTER=1 make e2e
```

`make e2e` ([e2e/run.sh](e2e/run.sh)) creates a kind cluster, installs Argo CD, applies the root app, waits until the platform and the dev app are Synced and Healthy, then checks behaviour (below). With `KEEP_CLUSTER=1` the cluster stays up:

```bash
kubectl -n argocd get applications
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo
kubectl -n argocd port-forward svc/argocd-server 8080:443        # https://localhost:8080, user admin
kubectl -n ingress-nginx port-forward svc/ingress-nginx-controller 8443:443
curl -k https://podinfo.dev.localhost:8443/                        # podinfo, message from ExternalSecret
kind delete cluster --name gitops-blueprint
```

### Bootstrapping any cluster by hand

These are the only two manual steps; `make e2e` runs the same ones.

```bash
# 1. Argo CD itself (server-side apply: its CRDs are too big for client-side apply)
kustomize build bootstrap/argocd | kubectl apply --server-side --force-conflicts -f -
kubectl -n argocd rollout status deploy/argocd-repo-server

# 2. AppProjects + the root Application
kustomize build bootstrap/root | kubectl apply -f -
```

From then on Argo CD pulls everything else from `main` of the public repo, including its own configuration. To run it from a fork, point everything at your repo first: `scripts/set-repo-url.sh https://github.com/<you>/gitops-platform-blueprint.git`. For a cluster that is not kind, copy `clusters/kind` to `clusters/<name>`, drop the kind patches (NodePort ingress, `--kubelet-insecure-tls`, single replicas) and set the root Application's `path`.

## How promotion works

`apps/<team>/<app>/overlays/<env>/kustomization.yaml` pins the image. To promote, run the **promote** workflow (or `make promote APP=storefront/podinfo FROM=dev TO=staging`). [scripts/promote.py](scripts/promote.py) copies the pin from the source overlay to the target, preserving comments, and refuses anything other than `dev -> staging` or `staging -> prod`. The workflow validates the result with a read-only token, then a second job with write access opens the pull request. Merging the PR is the deployment: Argo CD sees `main` change and syncs that one Application. Details and the reasons for the two-job split are in [docs/promotion.md](docs/promotion.md).

[PR #1](https://github.com/Aleem8088/gitops-platform-blueprint/pull/1) was opened by this workflow (dev -> staging, podinfo 6.17.0 -> 7.0.0). I left it open as an example of what a promotion looks like; its diff is one line.

## How it is tested

Everything CI runs is a `make` target, so a failure can be reproduced locally with the same command.

| Check | Command | What it proves |
|---|---|---|
| yamllint, ruff (lint + format), shellcheck, `helm lint --strict` per team file | `make lint` | style and obvious mistakes |
| `kyverno test`, 43 cases across the 5 policies | `make policy-test` | each policy passes good Pods/Deployments/CronJobs and rejects bad ones, including autogen rules for controllers |
| pytest | `make unit-test` | promotion script (allowed paths, digests, bad input, comment preservation), the CRD-to-JSON-schema converter, the Lua health checks (run with an embedded Lua), the team chart (quota merge, RBAC per env, AppProject scope, schema rejects bad team files), repo rules (charts pinned to exact versions, every chart repo allowed by its project, every Git source on `main`, every policy has a test) |
| `kustomize build` of every directory and overlay, `helm template` per team | `make render` | everything Argo CD would build actually builds |
| kubeconform `-strict` against Kubernetes 1.37 schemas plus schemas generated from the pinned charts' CRDs | `make validate` | no typo'd field survives, including in Argo CD, cert-manager, ESO and Kyverno resources |
| `kyverno apply` on each rendered overlay, with its namespace labels | `make validate` | the repo's own apps pass the policies the cluster will enforce |
| kind e2e | `make e2e` | the bootstrap works from the public repo; all 13 platform/team/dev Applications reach Synced+Healthy; HTTPS through ingress-nginx with a cert from `platform-ca`; podinfo returns the value from the ExternalSecret; Kyverno admits a compliant Deployment and rejects five broken ones, each for the right policy; a pod in `payments-dev` cannot reach `storefront-dev`; the HPA receives metrics |

The CRD schemas are generated by [scripts/crd_schemas.py](scripts/crd_schemas.py) from the same chart versions the Applications pin, so a chart upgrade that changes a CRD is validated against the new schema, not a stale third-party catalog.

`ci.yml` runs on every push and pull request. `e2e.yml` runs on pushes to `main`, weekly, and on demand; it checks that Argo CD synced exactly the commit being tested.

One measurement, so you know what to expect: in the [first e2e run](https://github.com/Aleem8088/gitops-platform-blueprint/actions/runs/50444419636) (GitHub-hosted `ubuntu-24.04` runner, 2026-12-19) all 13 Applications were Synced and Healthy 426 seconds after the root app was applied. About three of those minutes were the root app sitting at Degraded while `storefront-podinfo-dev` did not exist yet. My reading is that the `workloads` ApplicationSet tried to create the app before the `team-storefront` AppProject existed and only retried on its next reconcile; I have not confirmed that from the controller logs. One run, not a benchmark.

## Design decisions and trade-offs

- **Plain Applications for add-ons, ApplicationSets for teams and workloads.** Add-ons are few, need individual tuning (ignoreDifferences, server-side apply) and an order; one readable file each beats a generator. Teams and app environments are many and uniform, so generators fit.
- **Per-cluster directory, not values files per cluster.** `clusters/kind` is a Kustomize overlay over `platform/argocd` that patches Helm values inside the Application objects. The base stays written for a real cluster (LoadBalancer, 2-3 replicas, PDBs); kind-only hacks live in one visible place.
- **ignoreDifferences only where something else owns the field.** cert-manager's cainjector, ingress-nginx's webhook Job and ESO's cert controller write `caBundle` into webhook configurations; the HPA owns `Deployment.spec.replicas`. Each has a comment saying who owns the field. All of them use `RespectIgnoreDifferences=true` so a sync does not overwrite the field either.
- **Nothing that can delete the platform by accident.** No resources finalizer on root or add-on Applications; Argo CD does not prune itself; team namespaces have `Prune=false,Delete=false`; the teams ApplicationSet preserves resources when a team file is deleted.
- **Policies in two layers.** Pod Security Admission `restricted` on team namespaces is the baseline the API server enforces even if Kyverno is down. Kyverno adds the rules PSA does not have (registries, tags, labels, resources) and checks Deployments before any Pod exists. Kyverno's webhook fails closed, but only for namespaces with a `team` label, so a Kyverno outage cannot block system namespaces.
- **Kyverno 1.20 CEL policies.** Kyverno 1.20 no longer executes legacy `ClusterPolicy` objects, so the policies are `ValidatingPolicy` (policies.kyverno.io/v1) with CEL expressions and autogen for controllers.
- **No CPU limits required.** The policy requires CPU and memory requests and a memory limit. CPU limits cause throttling well below node capacity; requests already drive scheduling and quota.
- **metrics-server instead of kube-prometheus-stack.** The HPAs need resource metrics, and the whole platform has to fit a kind node in CI. A monitoring stack is in the "not done" list.
- **ingress-nginx is retired upstream.** Kubernetes retired ingress-nginx in March 2026; 4.15.1 is the last chart and gets no more security fixes. I kept it because it was part of the brief and is still everywhere, and pinned the final release. A real platform starting today should use a Gateway API implementation; swapping it here means replacing one add-on Application and the app's `Ingress` with an `HTTPRoute`.

## Limitations and what is not done

- **e2e tests `main` only.** The bootstrap points at the public repo, so pull requests get the static checks, not a cluster. Testing a PR in kind would need an in-cluster Git server or a per-branch root app; I did not build that.
- **One cluster, three namespaces.** dev, staging and prod are namespaces on the same cluster so all of it fits in kind. Real environments would be separate clusters; the `workloads` ApplicationSet would then use a matrix of a clusters generator and the directory generator.
- **No SSO.** Argo CD RBAC, project roles and Kubernetes RoleBindings bind to group names (`platform-admins`, `storefront-devs`, ...), but no identity provider is configured, so in practice only the Argo CD `admin` user exists.
- **Demo secret backend.** ESO's fake provider; real backends are documented in [docs/secrets.md](docs/secrets.md) but not tested. Any team namespace can read any key from the single store (gap and fixes described there).
- **Internal CA only.** No ACME/Let's Encrypt issuer, because the kind cluster has no public DNS.
- **Not built:** monitoring stack (Prometheus, alerting, dashboards), backups (Velero), automatic image updates, progressive delivery (Argo Rollouts), Renovate for Helm chart bumps (Dependabot here covers GitHub Actions and Python only; chart and CLI versions are bumped by hand), a policy against permissive team NetworkPolicies.
- **CI on promotion PRs needs a manual approval.** The PR is opened by `github-actions[bot]` with `GITHUB_TOKEN`, and GitHub holds the `ci.yml` run as "action required" until a maintainer approves it. The promote workflow runs the same validation before pushing; a GitHub App token would fix it properly.

## Repo layout

```text
bootstrap/
  argocd/              Argo CD install (pinned) + health checks (Lua) + RBAC
  root/                AppProjects + root Application (second manual apply)
clusters/kind/         the cluster the root app points at: platform + kind patches
platform/
  argocd/              what root syncs: projects, argocd self-app, add-ons, config apps, ApplicationSets
  cert-manager/        internal CA issuers
  external-secrets/    ClusterSecretStore (demo backend)
  kyverno-policies/    5 ValidatingPolicies + tests/<policy>/kyverno-test.yaml
charts/team-namespaces/ namespaces, quota, LimitRange, NetworkPolicies, RBAC, AppProject per team
teams/                 one YAML file per team
apps/storefront/podinfo/
  base/                Deployment, Service, HPA, Ingress, NetworkPolicy, ExternalSecret
  components/ha/       PDB + topology spread (staging, prod)
  overlays/{dev,staging,prod}/
scripts/               install-tools, render, validate, promote, crd_schemas, set-repo-url
tests/                 pytest
e2e/                   kind config, e2e runner, policy admission cases
docs/                  promotion, secrets, tenancy
```

## License

MIT, see [LICENSE](LICENSE).
