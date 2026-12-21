# One Git repo, a whole Kubernetes platform: how gitops-platform-blueprint works

Two `kubectl apply` commands bootstrap the cluster. After that, every change is a pull request, and Argo CD does the rest.

![How gitops-platform-blueprint works](img/how-it-works.svg)

I built this from scratch as a portfolio project, with sample data. The "app" is the public [podinfo](https://github.com/stefanprodan/podinfo) image, the two teams (storefront and payments) are made up, and the secret values are demo strings. The whole thing runs end to end on a kind cluster in CI.

## In one minute

- The platform (Argo CD itself, ingress-nginx, cert-manager, metrics-server, Kyverno, External Secrets) is declared in Git with every Helm chart pinned to an exact version.
- A single root Argo CD Application (app of apps) syncs everything in sync waves: AppProjects (-10), Argo CD (-5), add-ons (-3), add-on configuration and policies (-2), team namespaces (-1), workloads (0).
- Two ApplicationSets do the repetitive work: one Application per file in `teams/`, and one Application per `apps/<team>/<app>/overlays/<env>` directory.
- Kyverno checks every Pod and Deployment in a team namespace at admission. A compliant Deployment gets in; one with a `latest` tag, no resource requests or a non-approved registry is denied.
- Promotion is a pull request. `scripts/promote.py` copies an image pin from dev to staging or from staging to prod, and refuses every other direction. Merging the PR is the deployment.
- CI runs lint, 71 pytest tests, 43 `kyverno test` cases, kubeconform against generated CRD schemas, and a kind e2e that bootstraps from the public repo.

## The problem

Clusters that are set up by hand drift. Someone runs `helm upgrade` on an add-on from a laptop, a new team gets a namespace without a quota, and a prod deploy happens because a moving tag moved. Nobody can answer "what is running, and why?" without logging into the cluster.

A concrete version: the storefront team wants podinfo 7.0.0 in staging. Without a platform, someone with cluster access edits a Deployment, maybe in the wrong namespace, maybe with `:latest` because it was quicker. The change is not reviewed, there is no record of it, and the next person who installs the chart from scratch gets something different.

I wanted a layout where:

- the platform is declared and version-pinned in Git,
- a new team gets namespaces with guardrails by adding one small file,
- apps move dev -> staging -> prod by pull request, and only in that order,
- the cluster refuses workloads that break the rules, and CI refuses them earlier.

## How it works, step by step

The numbers match the diagram.

### 1. Merge to main

Everything starts with a change on `main` of the GitHub repo. The repo is the single source of truth: `bootstrap/` holds the Argo CD install and the root Application, `clusters/kind/` is the cluster the root app points at, `platform/` holds the add-ons, configuration and ApplicationSets, `teams/` has one YAML file per team, and `apps/<team>/<app>/overlays/<env>/` holds each environment of each app. Nobody runs `kubectl apply` after the bootstrap; the merge is the deploy.

### 2. Root app polls main

The root Application watches `clusters/kind` on `main` with automated sync, prune and self-heal turned on. Argo CD polls the repo (by default every three minutes), notices that `main` moved, and the root app goes from Synced to OutOfSync to Syncing. That is the status chip in the diagram.

`clusters/kind` is a Kustomize overlay over `platform/argocd` that patches Helm values inside the Application objects for kind (NodePort ingress, `--kubelet-insecure-tls` for metrics-server, single replicas). The base stays written for a real cluster.

### 3. Waves -10 to -2: projects, Argo CD, add-ons, configuration

Argo CD applies the root app's children in sync-wave order, and a wave only starts once the previous one is Healthy:

- **-10:** the `platform` and `tenancy` AppProjects.
- **-5:** the `argocd` Application, so Argo CD manages its own install from `bootstrap/argocd` after the first manual apply.
- **-3:** five pinned add-on charts: ingress-nginx 4.15.1, cert-manager v1.22.0, metrics-server 3.14.0, Kyverno 3.10.0 (app 1.20) and External Secrets 2.15.0. Their CRDs have to exist before anything uses them.
- **-2:** configuration that depends on those CRDs: the cert-manager issuers (self-signed root -> CA cert -> `platform-ca` ClusterIssuer), the External Secrets `ClusterSecretStore`, and the five Kyverno policies.

### 4. Teams (wave -1)

The `teams` ApplicationSet uses a Git files generator over `teams/*.yaml`. Each file becomes an Application called `team-<name>` that renders `charts/team-namespaces` with that file as its values. For storefront that means `storefront-dev`, `storefront-staging` and `storefront-prod`; payments skips staging and gets `payments-dev` and `payments-prod`.

Every namespace gets a ResourceQuota, a LimitRange, a default-deny NetworkPolicy (plus DNS egress and same-namespace traffic), RoleBindings for the team's groups, the Pod Security `restricted` labels, and a `team` label. The chart also creates the team's own AppProject, `team-<name>`, which can only deploy into that team's namespaces.

### 5. Workloads (wave 0)

The `workloads` ApplicationSet uses a Git directory generator over `apps/*/*/overlays/*`. Each directory becomes one Application, named from the path, for example `storefront-podinfo-dev`. The team segment of the path picks the AppProject, so a directory under `apps/storefront/` can only ever deploy into `storefront-*` namespaces. When Argo CD syncs one of these apps, its Deployment goes to the Kubernetes API server, where Kyverno's admission webhook sees it.

### 6. Kyverno admits

The five Kyverno `ValidatingPolicy` objects (CEL, `policies.kyverno.io/v1`) apply to any namespace with a `team` label. They require CPU and memory requests and a memory limit, forbid `latest` and untagged images, require `runAsNonRoot`, require labels, and restrict image registries. Autogen rules cover Deployments, StatefulSets, DaemonSets, Jobs and CronJobs, so a bad Deployment is caught before any Pod exists.

The podinfo overlays pass, so the Deployment is admitted and `storefront-podinfo-dev` becomes Synced and Healthy: podinfo 7.0.0 behind ingress-nginx, with a TLS certificate from `platform-ca` and a message delivered by an ExternalSecret.

### 7. Bad spec denied

The orange path. If a Deployment breaks a rule, the API server rejects it and nothing reaches the cluster. The e2e test checks this for real: it applies a compliant Deployment and five broken ones (`--dry-run=server`) into `storefront-dev`, and expects each broken one to be rejected by the policy named after its test case. For the `latest` case the denial message comes straight from the policy: "the `latest` tag is not allowed; pin a version".

The same policies run earlier too: `make validate` runs `kyverno apply` on each rendered overlay in CI, so a bad spec normally fails the pull request before Argo CD ever sees it.

### 8. Promotion PR

Dev runs podinfo 7.0.0 and staging runs 6.17.0, on purpose, so there is a real promotion to try. The `promote` workflow (or `make promote APP=storefront/podinfo FROM=dev TO=staging`) runs `scripts/promote.py`, which copies the `images:` pin from the dev overlay into the staging overlay and leaves everything else alone. The workflow validates the result, then opens a pull request. [PR #1](https://github.com/Aleem8088/gitops-platform-blueprint/pull/1) was opened this way (dev -> staging, 6.17.0 -> 7.0.0); its diff is one line. Merging it is step 1 again.

## Under the hood

### App of apps needs a health check Argo CD no longer ships

Sync waves only order things if Argo CD waits for each wave to be Healthy. For a parent app of apps, the children are `Application` resources, and Argo CD stopped computing health for that kind in v1.8. Without it, every child counts as Healthy the moment it exists, and all waves effectively run at once. I add the check back in `bootstrap/argocd/health/application.lua`:

```lua
local hs = {}
hs.status = "Progressing"
hs.message = "Waiting for the application to report health"

if obj.status ~= nil and obj.status.health ~= nil and obj.status.health.status ~= nil then
  hs.status = obj.status.health.status
  ...
end

return hs
```

It is wired into `argocd-cm` through the Kustomize config in `bootstrap/argocd/kustomization.yaml`, next to a second check for Kyverno's `ValidatingPolicy`, which only reports Healthy once Kyverno says the policy compiled and its webhook is configured. The trade-off: one slow child holds up every later wave. That is the point, but it also means one stuck add-on stalls the whole bootstrap, which is what the retries with backoff on every Application are for.

### The directory layout is the tenancy boundary

The `workloads` ApplicationSet derives the Application name, the destination namespace and the AppProject from the path (`platform/argocd/appsets/workloads.yaml`):

```yaml
  generators:
    - git:
        repoURL: https://github.com/Aleem8088/gitops-platform-blueprint.git
        revision: main
        directories:
          - path: apps/*/*/overlays/*
  template:
    metadata:
      name: "{{ index .path.segments 1 }}-{{ index .path.segments 2 }}-{{ .path.basename }}"
      ...
    spec:
      project: "team-{{ index .path.segments 1 }}"
      ...
      destination:
        server: https://kubernetes.default.svc
        namespace: "{{ index .path.segments 1 }}-{{ .path.basename }}"
```

Adding an environment is adding a directory, and there is no list to keep in sync. Because the project comes from the same path segment, and `team-storefront` only allows `storefront-*` destinations and a short list of namespaced kinds (no Secrets, no RoleBindings, nothing cluster-scoped), a directory cannot deploy into another team's namespace even if someone edits the overlay's namespace. I chose plain Applications for the five add-ons instead: they are few, each needs its own tuning (ignoreDifferences, server-side apply) and an order, and one readable file each beats a generator.

### Promotion only goes one way

`scripts/promote.py` is small on purpose. The rule that matters is two lines:

```python
PROMOTION_PATH = {("dev", "staging"), ("staging", "prod")}
...
    if (source, target) not in PROMOTION_PATH:
        allowed = ", ".join(f"{a}->{b}" for a, b in sorted(PROMOTION_PATH))
        raise PromotionError(f"{source}->{target} is not an allowed promotion ({allowed})")
```

So prod only ever gets what staging ran. The script copies `newTag`, `newName` and `digest` exactly, uses ruamel.yaml so comments in the target overlay survive, and exits `0` (promoted), `3` (nothing to do) or `2` (bad input).

The workflow around it is split into two jobs. `prepare` runs the script and the full validation (`make validate policy-test`) with a `contents: read` token, because that job downloads Helm charts and runs third-party CLIs. `open-pr` has `contents: write` and `pull-requests: write`, but only runs `git` and `gh` on the patch `prepare` produced. The trade-off is a slightly longer workflow and an artifact hand-off between jobs, in exchange for never giving write access to the job that runs downloaded tools.

### Policies in two layers, and the CEL rewrite

Kyverno 1.20 no longer executes legacy `ClusterPolicy` objects, so the policies are `ValidatingPolicy` resources with CEL expressions. From `platform/kyverno-policies/disallow-latest-tag.yaml`:

```yaml
spec:
  validationActions:
    - Deny
  ...
  matchConstraints:
    namespaceSelector:
      matchExpressions:
        - key: team
          operator: Exists
  ...
  autogen:
    podControllers:
      controllers: [deployments, statefulsets, daemonsets, jobs, cronjobs]
  ...
    - expression: >-
        variables.containers.all(c, !c.image.matches(':latest(@sha256:[a-f0-9]{64})?$'))
      message: the `latest` tag is not allowed; pin a version
```

The `namespaceSelector` is deliberate: the webhook fails closed, but only for namespaces with a `team` label, so a Kyverno outage cannot block `kube-system` or the add-ons. Underneath Kyverno, team namespaces carry Pod Security Admission `restricted`, which the API server enforces even if Kyverno is down. Kyverno adds what PSA does not cover: registries, tags, labels and resources. I do not require CPU limits, only CPU and memory requests and a memory limit, because CPU limits cause throttling well below node capacity.

## How I tested it

Everything CI runs is a `make` target, so a red check can be reproduced locally with the same command.

| Check | Command | Count / scope | Where |
|---|---|---|---|
| yamllint, ruff, shellcheck, `helm lint --strict` per team file | `make lint` | whole repo | CI (`ci.yml`) and local |
| pytest | `make unit-test` | 71 tests: 29 repo rules, 15 promote script, 10 Lua health checks, 10 team chart, 7 CRD schema converter | CI and local |
| `kyverno test` | `make policy-test` | 43 cases across the 5 policies | CI and local |
| render + kubeconform `-strict` + `kyverno apply` on each overlay | `make validate` | every Kustomize directory and overlay, `helm template` per team | CI and local |
| kind e2e | `make e2e` | 13 Applications Synced and Healthy, then behaviour checks | CI (`e2e.yml`) on pushes to `main`, weekly, on demand; local with Docker |

I re-ran the offline tests while writing this: `pytest` reported 71 passed, and `kyverno test platform/kyverno-policies/tests` reported "43 tests passed and 0 tests failed".

The e2e test checks behaviour, not just status. After all 13 platform, team and dev Applications are Synced and Healthy, it checks HTTPS through ingress-nginx with a certificate issued by `platform-ca`, that podinfo returns the message from the ExternalSecret, that Kyverno admits the compliant Deployment and rejects each of the five broken ones for the right policy, that a pod in `payments-dev` cannot reach podinfo in `storefront-dev`, and that the HPA receives metrics from metrics-server. In CI it also checks that Argo CD synced exactly the commit being tested (`EXPECTED_REVISION`).

The kubeconform schemas for CRDs are generated by `scripts/crd_schemas.py` from the same chart versions the Applications pin, so a chart upgrade that changes a CRD is validated against the new schema, not a stale third-party catalog.

One measurement: in the [first e2e run](https://github.com/Aleem8088/gitops-platform-blueprint/actions/runs/50444419636) (GitHub-hosted `ubuntu-24.04` runner, 2026-12-19) all 13 Applications were Synced and Healthy 426 seconds after the root app was applied. One run, not a benchmark.

## What broke along the way

Two things, both written up in the repo.

**The root app sat at Degraded for about three minutes in the first e2e run.** Of those 426 seconds, about three minutes were the root app waiting while `storefront-podinfo-dev` did not exist yet. My reading is that the `workloads` ApplicationSet tried to create the app before the `team-storefront` AppProject existed (that project comes from the team chart in wave -1) and only retried on its next reconcile. I have not confirmed that from the controller logs, so it is a hypothesis, not a diagnosis. It did not fail the run; it made it slower.

**CI on the promotion PR did not start by itself.** On PR #1, GitHub created the `ci.yml` run in the "action required" state, because the PR was opened by `github-actions[bot]` with `GITHUB_TOKEN`. It only ran after I approved it by hand. That is why the `prepare` job runs `make validate policy-test` itself before anything is pushed, and why the last commit before this post corrected the docs: CI on promotion PRs waits for approval, it is not silently skipped. The cleaner fix is a GitHub App token for the `open-pr` job; I did not set one up for a one-person repo.

## Limitations and what I'd do next

- **e2e tests `main` only.** The bootstrap points at the public repo, so pull requests get the static checks, not a cluster. Testing a PR in kind would need an in-cluster Git server or a per-branch root app.
- **One cluster, three namespaces.** dev, staging and prod are namespaces on one cluster so it all fits in kind. Real environments would be separate clusters, and the `workloads` ApplicationSet would use a matrix of a clusters generator and the directory generator.
- **No SSO.** RBAC binds to group names (`platform-admins`, `storefront-devs`, ...), but no identity provider is configured, so in practice only the Argo CD `admin` user exists.
- **Demo secret backend.** External Secrets uses its fake provider, and any team namespace can read any key from the single store. Real backends and the fix are described in `docs/secrets.md` but not tested.
- **Internal CA only.** No ACME issuer, because the kind cluster has no public DNS.
- **ingress-nginx is retired upstream.** 4.15.1 is the last chart. A platform starting today should use a Gateway API implementation; here that means replacing one add-on Application and the app's `Ingress` with an `HTTPRoute`.
- **Not built:** a monitoring stack, backups (Velero), automatic image updates, progressive delivery (Argo Rollouts), Renovate for chart bumps, a policy against permissive team NetworkPolicies, and a post-deploy verification gate between staging and prod. If I picked one next, it would be that gate: smoke tests or an SLO check before `staging -> prod` is allowed.

## Try it yourself

Needs Docker, plus bash and make (Linux, macOS, or WSL on Windows).

```bash
git clone https://github.com/Aleem8088/gitops-platform-blueprint.git
cd gitops-platform-blueprint
make tools
KEEP_CLUSTER=1 make e2e
```

Then look around:

```bash
kubectl -n argocd get applications
kubectl -n argocd port-forward svc/argocd-server 8080:443        # https://localhost:8080, user admin
kind delete cluster --name gitops-blueprint
```

To try a promotion locally: `make promote APP=storefront/podinfo FROM=dev TO=staging`, then `git diff apps/storefront/podinfo/overlays/staging`.

## Glossary

- **GitOps:** running infrastructure by declaring it in Git and letting a controller make the cluster match, instead of applying changes by hand.
- **Argo CD Application:** an object that says "render this path from this repo and keep it applied to this namespace".
- **App of apps:** an Application whose manifests are other Applications. Here the root app owns everything else.
- **Sync wave:** an annotation (`argocd.argoproj.io/sync-wave`) that orders resources within a sync; lower waves go first and must be Healthy before the next starts.
- **ApplicationSet:** a template plus a generator (Git files, Git directories, clusters, ...) that creates one Application per item.
- **AppProject:** an Argo CD boundary that limits which repos, namespaces and resource kinds an Application may use.
- **Kustomize overlay:** a directory that takes a shared base and patches it for one environment, for example a different image tag or replica count.
- **Admission controller:** code the Kubernetes API server calls before storing an object; it can reject the request. Kyverno is one.
- **CEL:** Common Expression Language, the small expression language Kubernetes and Kyverno 1.20 use for validation rules.
- **Pod Security Admission:** the built-in Kubernetes check that enforces the `baseline` or `restricted` pod security levels per namespace.
