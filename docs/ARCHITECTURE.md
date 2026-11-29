# Architecture and tradeoffs

## Service boundaries

Gateway owns HTTP ingress and the storefront. Catalog owns authoritative product definitions/prices. Orders owns checkout validation and durable order state in PostgreSQL. Shared server infrastructure is selected by `SERVICE_NAME`; the images and Kubernetes workloads are independently built and deployable. This intentionally shares infrastructure code while separating runtime ownership.

POST `/api/orders` accepts only product IDs and quantities, plus a UUID `Idempotency-Key`. It does not accept prices from clients. Orders canonicalizes/sorts the cart and hashes it, retrieves a matching previous order before making a new catalog call, then captures authoritative prices as integer cents. PostgreSQL's unique constraint serializes duplicate keys. `INSERT ... ON CONFLICT DO NOTHING` followed by a lookup makes concurrent retries return one committed order. Reusing a key for another cart returns 409. Replays still work if catalog is down after the original commit, provided PostgreSQL remains available.

Orders record immutable priced snapshots. A later catalog price change does not rewrite old orders. No payments, customer identities, stock reservations or stock counts are implemented. UUID lookup URLs are not an authentication system.

## Database consistency and lifecycle

Every request uses its own Psycopg connection and transaction. Success commits; exceptions roll back and connections close. Connections have a connect timeout plus statement and lock timeouts. This small lab does not use a persistent connection pool; add a bounded pool or PgBouncer before scaling to heavy traffic. Aggregate HPA/database connection budgets must be planned together.

The initial additive schema migration is protected by a transaction-scoped advisory lock and recorded in `schema_migrations`, allowing multiple orders pods to start safely. Future breaking migrations must use expand/contract compatibility and a controlled migration job; adding `CREATE TABLE IF NOT EXISTS` is not a complete migration framework. Transient connection/lock failures during initial migration are retried with a bounded startup budget; orders has a longer startup-probe allowance. Startup currently requires DDL privileges for this demo, another reason to move migrations to a separate identity for production.

Compose persists PostgreSQL, Grafana and Prometheus in named volumes. Local kind uses a single PostgreSQL StatefulSet and PVC. Production expects an existing `orbit-database` Secret pointing to external managed PostgreSQL; no database or cloud credentials are stored in Git. RDS provisioning, restore drills and multi-AZ behavior are outside the verified local scope.

## Dependency failures

Downstream HTTP calls have a four-second timeout. A circuit opens after three failed calls, blocks calls for ten seconds and permits one recovery probe. HTTP 4xx responses remain client errors and do not trip the breaker. POST requests are never blindly retried by the gateway: the caller controls retry using the same durable idempotency key.

Liveness checks only the running service process. Orders readiness also checks database/schema connectivity. Dependency outages return a bounded 503, while gateway liveness stays healthy. The gateway status endpoint checks catalog and orders in parallel. This avoids cascading liveness restarts when a dependency is unavailable.

Requests are limited to 16 KiB, validated, assigned UUID request IDs and logged once using structured JSON. Correlation IDs propagate gateway → orders → catalog. Unknown routes and individual order IDs share bounded metric labels to avoid high cardinality.

## Delivery and reconciliation ownership

GitHub Actions tests the application against PostgreSQL, waits for SonarQube's gate, builds/scans four images, creates SBOMs and publishes to GHCR. Registry digests identify the exact deployed bytes. Provenance attestations link images to the workflow; verification policy enforcement is not installed in the cluster. Scans, SBOM generation and provenance are configured in CI and must be verified after connecting the repository.

The GitOps job waits for every image job and validates a complete digest set before changing desired state. It opens a staging deployment PR. A separate verifier checks the live source version, checkout/replay and 100 successful requests, then proposes the same staged digests in a production PR. Freshness and digest-matching gates prevent stale evidence from changing desired state. CI has no kubeconfig or AWS deployment credential. ArgoCD reconciles the separately merged staging and production Git states. Branch protection is a repository setting and must be configured by the owner.

The local overlay uses Deployments; production gateway uses Argo Rollouts and ALB traffic weights. Catalog and orders remain rolling Deployments. The canary's success-rate and traffic-floor checks select only the new pod hash attached by PodMonitor relabeling. They must not blend stable and canary samples. The first deployment establishes a stable version; later updates exercise canaries.

ArgoCD ignores only Rollouts-owned Service hash selectors and ALB action annotations. Without those exclusions, self-healing could fight traffic routing. Automatic abort restores stable gateway traffic but does not change Git or roll other services back. Reverting the deployment PR is the durable recovery action. Service and database changes must remain backward-compatible across mixed revisions.

## Security and monitoring

Application pods run non-root, without extra capabilities, using read-only filesystems. Startup/readiness/liveness probes, surge capacity and termination draining support safe rolling updates. PDBs govern voluntary disruptions, not all failures.

Production NetworkPolicies deny ingress by default, allow gateway → orders/catalog, orders → catalog and monitoring namespace → application metrics. Gateway port 8080 permits ingress for ALB targets; ALB/security groups must constrain the source. Egress remains open for external database and DNS access. Policies only work if the cluster CNI enforces them; kind's default networking does not prove their enforcement.

Prometheus measures HTTP rates, error ratios, latency, committed orders, duplicate retries and database readiness. Database metrics report the actual readiness query, including during scrapes. Grafana provisions 15 panels. Alert rules include unavailable services, database outages, high error rates and latency; recording rules provide business-request error ratios. Alertmanager notification receivers must be configured separately.

References: [Psycopg transactions](https://www.psycopg.org/psycopg3/docs/basic/transactions.html), [Argo ALB routing](https://argoproj.github.io/argo-rollouts/features/traffic-management/alb/), [Kubernetes NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/), [GitHub artifact attestations](https://docs.github.com/en/actions/concepts/security/artifact-attestations).


## Cloud platform layer

The Terraform edition provisions two-AZ public/private/isolated subnets, EKS with a private endpoint and explicit administrator role, encrypted IMDSv2-only nodes, managed PostgreSQL, KMS, Secrets Manager metadata, service-account-scoped controller/secret IAM, AWS Backup and CloudWatch/SNS alarms. Public API CIDRs cannot be unrestricted. A separate S3 bootstrap module enables versioning, TLS-only access and native state locking.

The generated cloud overlays require an ACM certificate and hostname, redirect HTTP to HTTPS, keep staging ALB internal and mount the trusted RDS CA for verify-full database connections. Production autoscaling owns replica counts; ArgoCD ignores only that field and the existing Rollouts traffic-controller fields. The full dependencies, privilege limits, notification setup and deployment steps are in `docs/cloud/PLATFORM.md`.
