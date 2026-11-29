# Release, rollback and measurement

## Happy path

1. Change application code and open a source PR. Tests, manifest validation, SonarQube quality gate and all four container security scans must pass.
2. Merge source to main. CI publishes SHA-tagged images (desired state pins their published digests) and opens a deployment PR changing only the production image references.
3. Review and merge that PR. ArgoCD reconciles catalog and orders through rolling updates and gateway through Argo Rollouts.
4. Gateway traffic moves to 10%, pauses 60 seconds, runs five 30-second analysis observations, moves to 50%, repeats analysis, then moves to 100%. Analysis requires at least 20 canary requests in the two-minute window and at least 99% successful responses. Separate checkout-specific gates require at least 10 POST /api/orders requests and 99% success for the new gateway revision, so catalog traffic cannot conceal broken checkout. Use the load generator with `--checkout` (it creates demo database rows). Keep a load generator running. Failed/error analyses stop promotion and restore stable routing. Insufficient/NaN data can leave analysis inconclusive and require investigation; it must never be treated as a successful release.

Get rollout state using `kubectl --context "$KUBE_CONTEXT" -n orbit get rollouts,analysisruns,pods`. Install the optional kubectl Argo Rollouts plugin for its watch/dashboard commands. `kubectl argo rollouts get rollout gateway -n orbit --context "$KUBE_CONTEXT" --watch` shows progression.

## Failure exercise

Use a demo cluster. Publish a deliberately faulty gateway revision through the normal pipeline (for example, make `/api/products` return 503). Do not alter probe endpoints: this exercise should measure failed real requests while pods remain healthy. Keep the generator running. Verify the analysis fails, ALB canary weight returns to zero, and the stable gateway continues serving.

Automatic abort restores the previous gateway traffic but does not revert Git, and it does not roll catalog/orders back. Revert the deployment PR to restore the complete desired image set; ArgoCD then reconciles all four services. Repair the code before retrying. A rollout abort is a containment step, while the Git revert is the durable recovery step.

Do not test arbitrary malformed manifest changes on production. For emergency intervention, the Rollouts plugin can abort the gateway; record the intervention and reconcile Git immediately afterward.

## Availability and speed measurement

Run `scripts/load.py` across the entire deployment, through ALB (a Service port-forward bypasses weighted traffic routing). Record success/failure counts. Use external probes at an appropriate rate and inspect ALB access logs to distinguish rollout behavior from generator/network failures. Graceful draining, readiness and surge capacity support uninterrupted deployment, but measured zero failures are the evidence.

Record source merge time, CI finish time, deployment PR merge time, ArgoCD sync time and rollout Healthy time. Compare the same start/end milestones and workload to a manual baseline over several runs. Compute `(baseline_seconds - pipeline_seconds) / baseline_seconds * 100`. Do not claim a 60% reduction without those measurements. Human PR approval time should be reported separately.

## Monitoring and notifications

Grafana provides request rate by version, error ratio, p95 latency and scrape health. Metrics label unknown paths as `other` to avoid unbounded route labels. Prometheus rules cover service scrape failures and high error rates. Local Compose evaluates rules but has no Alertmanager receiver. The Kubernetes monitoring stack includes Alertmanager; configure `AlertmanagerConfig` plus a Secret for your notification integration before expecting messages.

SonarQube is bound to localhost in Compose; use an accessible server for hosted CI. Scanners and pinned image dependencies require periodic upgrades. Gate failures are actionable findings and should be investigated rather than bypassed.


## Database incident drill and compatibility

`make resilience` is a local-only exercise: it creates an order, confirms idempotent retries and conflicting payload rejection, stops PostgreSQL and verifies a 503 without gateway liveness failure, recreates the database container with its named volume, restarts orders, then re-fetches the original order and replays its original key. The script restores the database in a `finally` block. It does not prove a database backup/restore procedure; named-volume survival and disaster recovery are different properties.

Database readiness is visible in the ninth Grafana panel. `OrdersDatabaseUnavailable` fires after the measured dependency remains unavailable for 30 seconds. A short verification drill may recover before that duration. External notifications still require Alertmanager receivers.

Orders use an additive initial migration serialized by a PostgreSQL advisory transaction lock. Back up and test schema changes before deployment. Canary abort cannot reverse destructive SQL, and old/new gateway, catalog and orders revisions may coexist. Use expand/contract changes and compatible API contracts.
