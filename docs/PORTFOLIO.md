# Portfolio, résumé and interview guide

## Suggested résumé entry

**Multi-Environment AWS Platform & GitOps Delivery** | Terraform, AWS EKS/RDS/IAM/KMS, Python, Docker, ArgoCD, GitHub Actions, Prometheus/Grafana

- Built a four-service event-driven commerce platform with a PostgreSQL transactional outbox, SQS fulfillment, durable consumer deduplication and dead-letter handling; tested broker outages, concurrent publishers and lost acknowledgements.
- Implemented Terraform for a two-AZ AWS platform with private EKS, encrypted RDS, scoped workload IAM, managed backups and cloud alarms; validated production safeguards using mocked-provider tests.
- Built staged GitOps promotion with live API verification, immutable image digests, security scans, SBOMs and provenance; configured HPA, External Secrets and ALB canary gates for production.
- Instrumented 15 Grafana panels and structured request correlation; achieved 90% application coverage across 54 tests and observed 600 successful requests during local rolling restarts with no failures.

The pipeline/cloud bullets describe the implementation. After running the workflow and deploying in your account, you may say “deployed” or “operated” for those integrations. Until then, say “implemented/configured” rather than presenting them as production execution. Use your actual project dates. Do not reuse the 2024 dates for work completed later.

## Additional cloud engineering demonstration

Show `make cloud-validate` (seven Terraform mocked-provider scenarios), the two GitOps overlays, `scripts/promote.py` rejecting expired/changed-image evidence, and `make restore-drill` restoring orders into an isolated database. Explain that the Terraform tests do not create AWS infrastructure. After an actual approved deployment, replace configuration-only claims with observed cloud results and attach the saved plan, apply, ArgoCD, HPA and RDS evidence.

## Evidence to attach

Use the latest `docs/VERIFICATION.md` for test count and measured coverage. Preserve successful GitHub Actions runs, the four GHCR image digest references, the GitOps PR, ArgoCD sync screenshot, Rollouts/AnalysisRun status, Grafana screenshot and load-test output once you have cloud access. They demonstrate different stages; a green local test is not evidence of an EKS rollout.

A 60% deployment improvement needs a timed baseline. Define the same start/end milestones, collect multiple comparable runs and compute `(baseline - automated) / baseline * 100`. Report approval waiting time separately. “Zero downtime” requires continuous external probes throughout the deployment and evidence from the actual environment.

## Five-minute live demonstration

1. Open the storefront at localhost:8080. Show the catalog, cart and live health of the gateway, catalog and orders services.
2. Place a demo order. Refresh and show its PostgreSQL-backed total and order ID.
3. Run `make smoke` to demonstrate repeatable replay/conflict checks. Explain that a retry after a lost HTTP response cannot create another order with the same key.
4. Open Grafana at localhost:3000/d/orbit. Send traffic with `python3 scripts/load.py http://localhost:8080 --seconds 120` and explain the request, latency, business and database panels.
5. Run `make resilience` in this local demo. Show the expected dependency failure, recovery and retained order. Explain why liveness stays healthy while readiness reports database failure.
6. Walk through `.github/workflows/ci.yaml` and `deploy/argocd/application.yaml`. Show how image publication proposes Git state instead of pushing changes directly into the cluster. If you have deployed EKS, show a second-release canary and an intentionally failed rollout in a disposable environment.

## Interview explanations

**Why a database unique constraint instead of an in-memory flag?** Multiple replicas and restarts do not share process memory. A unique idempotency key at the storage boundary gives one winning commit; losing concurrent transactions read the already committed order. A canonical payload hash detects reuse for different contents.

**What happens if the request times out after the database commits?** The client retries using the same key. Orders finds the previous record and returns it. A new key would mean a new intent and can create another order.

**Why a circuit breaker as well as a timeout?** A timeout bounds one call. A circuit breaker reduces repeated load on a failing dependency and admits one probe after a cooldown. It does not replace an end-to-end timeout budget or database connection limits.

**What is the GitOps boundary?** CI builds and describes desired state in Git. ArgoCD reconciles that state using cluster credentials. CI does not need direct cluster access. A merged deployment PR gives an auditable release/revert operation.

**Why use image digests?** SHA-like tags can still be overwritten by a registry writer. A digest identifies content. An SBOM describes components and an attestation describes provenance; neither is an admission policy by itself.

**What does automatic rollback actually cover?** Gateway canary failure restores stable traffic. It does not reverse schema/data changes, roll catalog/orders back, or fix Git. The durable action is a compatible release or a Git revert.

**What would you improve next for production?** Authentication and authorization, managed PostgreSQL backup/restore tests, separate migration privileges, connection pooling, TLS/DNS, image admission policy, load-tested capacity and enforced notification routing. Choose improvements you can explain rather than claiming they already exist.
