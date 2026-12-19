# Secrets

No secret value is ever committed to this repo. Apps describe *which* secret they need with an `ExternalSecret`; the [External Secrets Operator](https://external-secrets.io) fetches the value from a backend and writes a normal Kubernetes `Secret` that only exists in the cluster.

## How it fits together

```mermaid
flowchart LR
  subgraph git[Git: this repo]
    es[ExternalSecret<br/>apps/storefront/podinfo]
    css[ClusterSecretStore platform-secrets<br/>platform/external-secrets]
  end
  backend[(Secret backend<br/>fake provider here,<br/>AWS SM / Vault in real use)]
  eso[External Secrets Operator]
  secret[Secret podinfo-secrets<br/>in storefront-dev]
  pod[podinfo pod<br/>env PODINFO_UI_MESSAGE]

  es --> eso
  css --> eso
  eso -- reads key --> backend
  eso -- writes --> secret
  secret --> pod
```

- **Apps** reference one logical store, `platform-secrets`, and a key such as `storefront/dev/podinfo/ui-message`. They do not know or care what the backend is.
- **The platform** owns the `ClusterSecretStore`. It is restricted with `spec.conditions` to namespaces that carry a `team` label, so only team namespaces can use it.
- **Team AppProjects do not allow the `Secret` kind** (see `charts/team-namespaces/templates/appproject.yaml`), so a team cannot sync a plain Secret from Git even by mistake. ExternalSecret is allowed; SecretStore and ClusterSecretStore are not, so teams cannot point ESO at a backend of their own choosing.

## What runs in this repo: the fake provider

`platform/external-secrets/cluster-secret-store.yaml` uses ESO's `fake` provider. The "secret" values are plain strings in that file, so the whole flow works on kind with no cloud account and the e2e test can assert that the value reached the pod (it curls podinfo and checks the message). They are demo values, not secrets, and anybody can read them.

## Swapping in a real backend

Only the `ClusterSecretStore` changes. Apps and their `ExternalSecret`s stay the same as long as the keys exist in the backend. Two common shapes are below. **I have not run these**; they show the shape of the change, and the account IDs, ARNs and hostnames are left for you to fill in.

AWS Secrets Manager with EKS Pod Identity or IRSA (the ESO controller's service account gets an IAM role that can read `storefront/*`, `payments/*`, ...):

```yaml
apiVersion: external-secrets.io/v1
kind: ClusterSecretStore
metadata:
  name: platform-secrets
spec:
  conditions:
    - namespaceSelector:
        matchExpressions:
          - key: team
            operator: Exists
  provider:
    aws:
      service: SecretsManager
      region: eu-west-1
      # No auth block: ESO uses the IAM role bound to its own service account.
```

HashiCorp Vault with Kubernetes auth:

```yaml
apiVersion: external-secrets.io/v1
kind: ClusterSecretStore
metadata:
  name: platform-secrets
spec:
  conditions:
    - namespaceSelector:
        matchExpressions:
          - key: team
            operator: Exists
  provider:
    vault:
      server: https://vault.example.internal:8200
      path: kv
      version: v2
      auth:
        kubernetes:
          mountPath: kubernetes
          role: external-secrets
          serviceAccountRef:
            name: external-secrets
            namespace: external-secrets
```

## Known gap: one store for every team

With a single `ClusterSecretStore`, any team namespace can request any key the backend lets ESO read, including another team's. The condition only stops non-team namespaces. In a real setup I would do one of these:

1. One `ClusterSecretStore` per team (rendered by `charts/team-namespaces`), each with `conditions` limited to that team's namespaces and backed by an IAM role or Vault role that can only read that team's prefix.
2. Keep one store, and add a Kyverno policy that rejects an `ExternalSecret` whose `remoteRef.key` does not start with the namespace's `team` label.

Option 1 is stronger because the backend itself enforces the boundary. I left it out here because the fake provider has no access control to demonstrate it with.

## Rotation

`refreshInterval: 1h` on the ExternalSecret means a rotated value reaches the `Secret` within an hour. podinfo reads it as an environment variable, so pods only see the new value after a restart. For values that must change without a restart, mount the Secret as a file instead, or add a tool such as Stakater Reloader (not included here).
