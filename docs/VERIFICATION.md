# Event-driven platform verification — 2026-11-29

Current results were measured locally on Docker Desktop and an isolated kind cluster. Cloud infrastructure behavior is distinguished from local runtime evidence.

| Check | Result |
|---|---|
| Full PostgreSQL/SQS-protocol test suite | **60 tests passed**, none skipped |
| Application coverage | **90%**, required floor 80% |
| Messaging and worker module statement coverage | 100% in the measured suite |
| Order-store statement coverage | 97% |
| Atomic order/event commit | A rejected outbox write rolled back the order |
| Legacy writer compatibility | A direct older-style order insert produced an event via the database trigger and fulfilled successfully |
| Correlation | HTTP request UUID matched the committed event correlation UUID |
| Parallel publishers | Eight concurrent claims leased eight different events |
| Lease fencing | Expired lease was reclaimed; the stale publisher could not mark it complete |
| Parallel consumers | Concurrent duplicate deliveries committed exactly one receipt |
| Lost acknowledgement | Real SQS-protocol redelivery preserved one receipt and the original fulfillment timestamp |
| Broker network failure | Delivery intent remained pending; recovery fulfilled the original order |
| Poison delivery | Unsupported message retried, remained unacknowledged and moved to DLQ |
| Live local chaos drill | Checkout/replay worked while the broker was stopped; recovery, duplicate handling and tracked poison-message cleanup passed |
| Configuration validation | 36 YAML files parsed; local/staging/production Kustomize overlays rendered; PodMonitor service inventory checked |
| Generated cloud bundles | Staging and production rendered with HTTPS, worker IAM, real SQS URLs and RDS CA mounts on orders/worker; no local broker endpoint injected |
| Terraform | Platform/bootstrap schemas and formatting passed; **7 mocked-provider scenarios passed**, no AWS resources created |
| CI workflows | CI, infrastructure and production-promotion workflows passed actionlint 1.7.7 |
| Runtime images | All four application images passed Trivy HIGH/CRITICAL gates with zero findings and no vulnerability exceptions |
| Software bills of materials | CycloneDX files generated for all four application images |
| Monitoring | Four healthy Prometheus application targets; **15 Grafana panels** verified through authenticated dashboard API |
| Prometheus rules | promtool passed: seven alert rules plus two recording rules |
| Kubernetes event flow | Order committed, published through the persistent broker, fulfilled asynchronously and observed through the gateway |
| Kubernetes rolling traffic test | **600 successful requests, zero failures**, across gateway/orders/worker rolling restarts |
| Rolling request mix | New checkouts, replayed checkouts, persisted lookup and catalog requests; final order also reached fulfilled state |
| Rolling sample duration | 600-request loop completed in about 64 seconds on the final measured run |
| Logical recovery drill | All orders, outbox rows and receipts exactly matched in an isolated restored database; the snapshot contained 17 orders |
| Restored behavior | A new insert into the restored database successfully fired the restored outbox trigger |
| Existing context | Remained `kind-cloud-edge`; lab used its own `/tmp/orbit-lab-kubeconfig` |
| Database resilience drill | Gateway stayed live during PostgreSQL stop; Orders returned 503; recreation and Orders restart retained the original order and idempotency key |

## GitHub readiness follow-up — 2026-11-29

The full suite was rerun after adding a regression test that rejects duplicate service entries without modifying the GitOps manifest: 57 tests passed, none skipped, with 90% application coverage. YAML validation, all three Kustomize overlays and shell syntax checks also passed. Additional CLI regression tests verify that invalid release options and mixed-commit artifacts are rejected before modifying the deployment manifest. A CI-style digest update also produced a matching release record successfully. Provider locks were regenerated for the Terraform registry to match CI; local and CI initialization now use read-only lock files.

## Reliability follow-up — 2026-11-29

The full suite passed with 58 tests, none skipped, and 90% application coverage. A new regression test simulates truncated HTTP responses and a disconnected circuit-breaker recovery probe, then verifies successful recovery. Downstream HTTP protocol failures now follow the normal unavailable-service path.

CI now reports tests independently of the SonarQube quality job and transfers coverage through an artifact. Publication still requires successful tests and quality analysis. Fork PRs may build and scan after tests while the secrets-dependent quality job is skipped; publication remains disabled for every PR. All three GitHub workflows passed actionlint 1.7.7 after this change; YAML parsing, all three Kustomize overlays and shell syntax checks also passed. Actual GitHub-hosted execution remains pending repository setup.

## Release integrity follow-up — 2026-11-29

The full integration suite passed with 60 tests, none skipped, and 90% application coverage. Three focused digest-recorder tests passed afterward, including an additional test of the release JSON and GitHub step output. Digest selection rejects unrelated repositories, missing digests, malformed digests and conflicting matches instead of trusting Docker's first entry. Release records are written through a temporary file.

All workflow jobs now have explicit timeouts (30 minutes, with 90 minutes allowed for infrastructure apply). Image matrix jobs finish independently to preserve all available security reports. Failed tests attempt to export coverage and broker logs into a seven-day diagnostic artifact before broker cleanup. Missing published-image records fail artifact upload. All workflows passed actionlint 1.7.7; repository configuration and GitHub-hosted runtime verification remain outstanding.

## Reproduce

```sh
make test validate PYTHON=/tmp/orbit-gitops-venv/bin/python
make events-chaos PYTHON=/tmp/orbit-gitops-venv/bin/python
make restore-drill PYTHON=/tmp/orbit-gitops-venv/bin/python
make cloud-validate TF=/tmp/orbit-terraform-tools/terraform
make cluster
python3 scripts/verify_rollout.py
```

The full test helper creates and removes isolated PostgreSQL and SQS-compatible broker containers. Cloud validation mocks AWS/TLS providers. The rolling-test helper uses a temporary Kubernetes Job, records progress and checks final fulfillment. An earlier attempt exceeded its 120-second harness deadline without collecting final results; the bounded rerun used a 300-second deadline and progress logging and completed in about 64 seconds with zero failures. This is a functional availability sample, not a throughput/SLA guarantee.

The live Docker rebuild and restore drill initially overlapped and interrupted local startup. They were rerun sequentially; application/event smoke checks passed afterward. Backup archives and verification hashes are private local artifacts in ignored `backups/`. Source and restored data were compared before a separate trigger probe was inserted only into the disposable restore target.

Local scan reports/SBOMs are in ignored `artifacts/`. Scans apply to the tested local ARM64 builds and the vulnerability database used at scan time. CI scans its own builds. The queue emulator is a development/test dependency; production Terraform uses managed SQS.

The initial runtime security findings recorded in earlier iterations were resolved by switching to a digest-pinned Python Alpine base, applying available vendor updates and removing unused runtime packaging tools. The HIGH/CRITICAL gate was not weakened.

## Limits and external setup

GitHub-hosted workflow execution, SonarQube analysis, GHCR publication/attestation, AWS provisioning, ArgoCD reconciliation, managed-SQS IAM behavior, ALB canaries, cloud autoscaling, External Secrets synchronization, RDS TLS and CloudWatch/SNS delivery remain unexecuted against external accounts. Provider schema validation/mocked tests and SQS-compatible local tests do not prove AWS deployment or complete service parity.

Browser visual interaction could not be inspected because the browser host was unavailable and native Chrome automation timed out. Frontend JavaScript syntax was checked; backing APIs and dashboard provisioning were tested directly.

The temporary kind cluster and integration containers were removed after verification. The Docker storefront, worker, persistent broker and monitoring remain running on localhost, with the user's Grafana credentials preserved in ignored `.env`.

These measurements do not establish universal zero downtime, exactly-once transport, an EKS SLA or a historical 60% deployment-time improvement. See [event guarantees and recovery boundaries](EVENTS.md).
