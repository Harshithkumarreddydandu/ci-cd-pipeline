# Orbit — Multi-Environment AWS Platform & GitOps Delivery

A résumé portfolio project with **four Python services**, **PostgreSQL**, **Docker**, **GitHub Actions**, **ArgoCD**, **Kubernetes/EKS**, **Argo Rollouts**, **SonarQube**, **Trivy**, **Prometheus** and **Grafana**.

The application supports real persisted demo orders, authoritative catalog pricing, transactional idempotency, concurrent retries, dependency circuit breakers, request correlation and visible service readiness. It collects no payment or personal information.


## Event-driven fulfillment

Checkout now commits an outbox event with each order. A separate worker publishes to SQS and processes deliveries using a durable receipt ledger. Queue outages do not block checkout; duplicate deliveries do not repeat fulfillment. The storefront shows pending/fulfilled state and delivery telemetry.

Read [the event architecture and failure drills](docs/EVENTS.md). Run `make events-chaos PYTHON=/tmp/orbit-gitops-venv/bin/python` to exercise broker outage, duplicate delivery and dead-letter handling locally. The local broker is SQS-compatible ElasticMQ; production uses managed AWS SQS.

## Cloud platform edition

The project now includes an AWS platform layer in `infra/terraform`: two-AZ networking, private EKS, managed RDS PostgreSQL, KMS encryption, scoped workload IAM, AWS Backup, CloudWatch alarms and an encrypted operations topic. Terraform has native mocked-provider tests and committed provider lock files. The bootstrap module creates versioned, locked, private S3 state storage.

Staging and production are separate GitOps environments. CI first proposes staging digests; a separate workflow checks the running release and proposes the same digests to production. Production includes HPA/Cluster Autoscaler integration, External Secrets, HTTPS configuration and persistent encrypted monitoring storage. `make restore-drill` verifies an actual logical backup into an isolated PostgreSQL target.

Start with [the cloud platform runbook](docs/cloud/PLATFORM.md) and [the promotion design](docs/cloud/PROMOTION.md). These cloud resources are implemented and validated offline; no AWS infrastructure has been created during this upgrade.

## Run the complete local demo

Requires Docker with Compose and Python 3.11+. Run from this directory:

```sh
python3 scripts/setup_env.py
docker compose --profile monitoring up --build -d
python3 scripts/verify_stack.py
```

`setup_env.py` generates missing credentials and preserves existing ones. Do not commit `.env`.

| Component | URL / access |
|---|---|
| Storefront, cart, checkout, order history and service status | http://localhost:8080 |
| Grafana dashboard | http://localhost:3000/d/orbit |
| Prometheus and alert states | http://localhost:9090 |
| Catalog API | http://localhost:8081/api/products |
| Orders liveness | http://localhost:8082/healthz |
| Fulfillment worker readiness | http://localhost:8083/readyz |
| Event delivery telemetry | http://localhost:8080/api/events |
| Local SQS-compatible endpoint | http://localhost:9324 |
| PostgreSQL | Internal Docker network only |

Grafana login is `admin` and `GRAFANA_PASSWORD` from `.env`. All published local ports bind to `127.0.0.1`. Database, Grafana and Prometheus use named volumes. Restarting/recreating containers preserves those volumes. `docker compose --profile monitoring --profile quality down` stops services; adding `--volumes` deletes persisted data.

Add products, submit a demo order, refresh and inspect its saved total. The checkout request includes a UUID idempotency key. Failed requests can be retried safely with the same key. The UI shows only order IDs saved by the current browser; orders themselves live in PostgreSQL.

## Architecture

```mermaid
flowchart LR
  Browser[Storefront / Cart / Order history] --> Gateway[Gateway :8080]
  Gateway --> Catalog[Catalog :8080]
  Gateway --> Orders[Orders :8080]
  Orders --> Catalog
  Orders --> PG[(PostgreSQL / orders + outbox)]
  Worker[Fulfillment worker] --> PG
  Worker --> SQS[SQS / dead-letter queue]
  Prom -->|scrapes| Worker
  Prom[Prometheus] -->|scrapes| Gateway
  Prom -->|scrapes| Catalog
  Prom -->|scrapes| Orders
  Grafana[Grafana / 15 panels] --> Prom
```

```mermaid
flowchart LR
  PR[Source PR] --> Tests[Real PostgreSQL integration tests]
  Tests --> Quality[SonarQube quality gate]
  Quality --> Build[Build four images]
  Build --> Security[Trivy HIGH/CRITICAL gate + SBOM]
  Security --> GHCR[Publish + provenance attestation]
  GHCR --> StagePR[Staging GitOps PR with immutable digests]
  StagePR --> Staging[Staging ArgoCD + live API verification]
  Staging --> Git[Reviewed production PR: same digests]
  Git -->|merge| Argo[Production ArgoCD]
  Argo --> EKS[EKS + ALB]
  EKS --> Canary[Gateway 10 / 50 / 100% canary]
  Prometheus[Revision-specific Prometheus analysis] --> Canary
  Canary -->|failed gate| Abort[Restore stable gateway traffic]
```

## What makes the implementation substantial

- **Durable checkout:** PostgreSQL transactions, database-enforced unique idempotency keys, canonical payload hashes, integer-cent server pricing and safe conflict responses. Concurrent retries are tested against an actual database.
- **Failure handling:** bounded dependency calls, a thread-safe circuit breaker with a single recovery probe, independent liveness/readiness, bounded request bodies, UUID request IDs propagated between services, structured JSON completion logs and graceful shutdown.
- **Delivery controls:** all four images must pass before a staging deployment PR is proposed. Production image references use registry digests, with CycloneDX SBOM artifacts and build provenance attestations. CI has no Kubernetes credential.
- **Kubernetes:** non-root workloads, dropped capabilities, read-only application filesystems, startup/readiness/liveness probes, resource requests/limits, disruption budgets, zero-unavailable rolling updates and production ingress NetworkPolicies.
- **Progressive delivery:** ALB traffic-weighted gateway canaries, isolated revision metrics, a minimum traffic gate, success-rate checks and automatic abort. Durable recovery is a Git revert.
- **Observability:** service request/error/latency metrics, confirmed orders, duplicate prevention, database readiness, alert rules, recording rules and 15 Grafana panels. External notification receivers require configuration.

## Repeatable verification

This folder's name contains a colon; Python virtual environments must live in a path without colons:

```sh
python3 -m venv /tmp/orbit-gitops-venv
/tmp/orbit-gitops-venv/bin/pip install -r requirements-dev.txt
make test validate PYTHON=/tmp/orbit-gitops-venv/bin/python
make smoke
make resilience
make scan
make restore-drill
```

`make test` starts an isolated temporary PostgreSQL container, runs the full test suite with coverage, and removes that test container. The coverage floor is **80%**. `make unit` skips database integration tests if `TEST_DATABASE_URL` is absent; it is not a substitute for the full suite. The test runner requires Docker and free local ephemeral ports.

`make resilience` briefly stops/recreates this project's database, verifies that requests fail with 503 while the gateway stays live, then verifies recovery and order persistence. Run it on the local demo only. It preserves the database volume and restores PostgreSQL in a `finally` block.

See [recorded verification](docs/VERIFICATION.md) for the exact checks completed and the cloud integrations that remain unexecuted.

## Local Kubernetes

Requires `kind`, `kubectl`, `rg` and Docker:

```sh
make cluster
kubectl --kubeconfig /tmp/orbit-lab-kubeconfig -n orbit port-forward svc/gateway 8085:8080
```

Test rolling updates with `python3 scripts/verify_rollout.py` after the cluster is ready. It sends checkout/replay/lookup/catalog traffic while restarting gateway and orders; the temporary test Job is removed afterward.

Open http://localhost:8085. The helper creates a dedicated `orbit-lab` cluster and kubeconfig, builds/loads four application images and the local broker image, provisions a database Secret from `.env`, deploys PostgreSQL and broker StatefulSets/PVCs and waits for all workloads. It does not change your normal current context. On repeated runs, the helper restarts the Deployments to use the newly loaded `:local` images; production uses immutable digests instead.

Delete only this lab when done: `kind delete cluster --name orbit-lab --kubeconfig /tmp/orbit-lab-kubeconfig`. This removes its database PVC; Compose data is separate.

## GitHub / AWS deployment

Use the [Terraform cloud platform runbook](docs/cloud/PLATFORM.md) for the full cloud edition. The original eksctl runbook remains an optional manual bootstrap path.


Follow [deployment setup](docs/DEPLOYMENT.md), [release and incident operations](docs/OPERATIONS.md), and [design decisions](docs/ARCHITECTURE.md). Requires your GitHub repository, a reachable SonarQube instance, AWS access, EKS platform components and an external PostgreSQL database.

| GitHub setting | Required value |
|---|---|
| Secret `SONAR_TOKEN` | Analysis token for project `orbit-gitops` |
| Variable `SONAR_HOST_URL` | SonarQube URL reachable by the runner |
| Repository Actions setting | Allow Actions to create pull requests |
| Built-in `GITHUB_TOKEN` | Package publication, attestations, staging/production PRs |
| Environment variable `STAGING_BASE_URL` | Reachable HTTPS URL for production promotion verification |

Public repositories support the intended public provenance workflow; private repositories may require GitHub plan features. Use narrowly scoped GitHub App tokens if required PR checks must run on bot-created deployment PRs: GitHub's default token does not trigger subsequent workflows for those PRs. Use branch protection and review before merging deployment changes. Pin reviewed action commit SHAs before adopting for a production organization.

GitHub Actions reports application tests and the SonarQube quality gate as separate jobs. Tests and the coverage artifact remain independently visible while SonarQube is being configured. Image publication still requires both jobs to pass. Failed test runs preserve available coverage and broker logs for seven days; image jobs finish independently so all available scan reports are retained. Published digests are matched to the exact GHCR repository before release records and provenance are created. Fork pull requests run tests and image security scans without receiving SonarQube secrets or publishing images.

Local SonarQube is available with `docker compose --profile quality up -d sonarqube` at http://localhost:9000. GitHub-hosted runners cannot access this localhost server; supply an externally reachable server or an isolated self-hosted runner. Missing Sonar settings block publishing. Fork PRs do not receive those secrets. The scanner uses a pinned official Trivy 0.76.2 container digest through `scripts/scan_image.py`, shared between local checks and CI. Review the [official security advisory](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23) when updating scanner dependencies; the older action reference was removed. Reports and SBOMs are written to ignored `artifacts/`. Trivy intentionally fails on all HIGH/CRITICAL image findings; review/update affected dependencies rather than bypassing the gate.

## Résumé and demonstration

Use [the portfolio and interview guide](docs/PORTFOLIO.md) for defensible résumé bullets and a live demonstration sequence. Describe EKS/ArgoCD as configured until deployed and verified in your own account. Do not claim a historical 60% speed improvement or universal zero downtime without measurements.

This is a production-pattern learning project, not a finished public commerce service. It has no authentication, payment, stock reservation or customer data. Order UUIDs act as unguessable lookup references, not access-control credentials. Local PostgreSQL is single-instance; production should use managed PostgreSQL with backups, TLS and restricted networking. Review database migration privileges, TLS/DNS and notification receivers before real external use.
