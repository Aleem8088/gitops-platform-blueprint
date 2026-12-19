# Namespaces as a service

A team gets everything it needs to deploy by adding one file to `teams/`. The `teams` ApplicationSet (git files generator) creates an Argo CD Application per file, and that Application renders `charts/team-namespaces` with the file as its values.

## What a team file produces

For `teams/storefront.yaml` with environments `dev`, `staging` and `prod`:

| Object | Where | Purpose |
|---|---|---|
| `Namespace` `storefront-<env>` | cluster | labelled `team`, `env`, Pod Security `restricted` (enforce, warn, audit); annotated so Argo CD never prunes or deletes it |
| `ResourceQuota` `team-quota` | each namespace | CPU/memory requests, memory limits, pod count, no LoadBalancer or NodePort Services |
| `LimitRange` `team-defaults` | each namespace | default requests and memory limit for containers that set none, plus a per-container max |
| `NetworkPolicy` `default-deny-all` | each namespace | no ingress, no egress |
| `NetworkPolicy` `allow-dns-egress` | each namespace | DNS to kube-dns only |
| `NetworkPolicy` `allow-same-namespace` | each namespace | pods in one namespace may talk to each other |
| `RoleBinding` `team-developers` | each namespace | the team's developer group gets `edit` where `access: edit`, otherwise `view` |
| `RoleBinding` `team-viewers` | each namespace | optional read-only group |
| `AppProject` `team-storefront` | argocd | deploy only into `storefront-*`, only from allowed repos, only allowed kinds, sync windows |

Everything app-specific (for example "let ingress-nginx reach my pods on 9898") is the app's own NetworkPolicy, in the app's overlay.

## Adding a team

```yaml
# teams/search.yaml
name: search
description: Search API
groups:
  developers: [search-devs]
environments:
  dev:
    access: edit
  prod:
    access: view
```

Merge it, and within one Argo CD refresh the namespaces, guardrails and the `team-search` project exist. Then the team adds `apps/search/<app>/overlays/<env>/` and the `workloads` ApplicationSet picks it up.

The chart validates the file with `values.schema.json` (name format, only `dev`/`staging`/`prod` as environments, `access` must be `edit` or `view`) and `make lint` runs `helm lint --strict` against every team file, so a typo fails CI instead of the sync.

## Removing a team or an environment

Deliberately manual:

- The `teams` ApplicationSet has `preserveResourcesOnDeletion: true`. Deleting a team file deletes the Application but leaves its namespaces and everything in them.
- Namespaces carry `argocd.argoproj.io/sync-options: Prune=false,Delete=false`. Dropping an environment from a team file does not delete that namespace.

So tearing down is: remove the file, check nothing is still running, then `kubectl delete namespace` by hand. Losing a production namespace because someone edited a YAML list is the failure I wanted to rule out.

## Isolation, and what it does not cover

- **Argo CD**: a team's apps run in its own AppProject. The `workloads` ApplicationSet derives the project from the directory (`apps/<team>/...` -> `team-<team>`), so a directory cannot target another team's namespace, and the project rejects cluster-scoped kinds and `Secret`, `ResourceQuota`, `LimitRange`, `RoleBinding`.
- **Kubernetes RBAC**: groups only get namespaced roles. They only mean something once an SSO provider that emits group claims is wired into the API server and Argo CD, which this repo does not do.
- **Network**: default deny in both directions. The e2e test runs a pod in `payments-dev` and checks it cannot reach podinfo in `storefront-dev`.
- **Not covered**: teams can still add a permissive NetworkPolicy to their own namespace (NetworkPolicy is an allowed kind so apps can open the ports they need). A Kyverno policy that forbids cross-namespace `from`/`to` rules would close that; I have not written it. Node-level isolation (dedicated node pools, taints) is also out of scope.
