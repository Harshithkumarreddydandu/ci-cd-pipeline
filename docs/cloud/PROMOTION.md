# Staging-to-production promotion

CI publishes/scans the four service images and proposes a **staging** PR, including `deploy/releases/staging.json`. Merging it lets staging ArgoCD reconcile those digests. A source build no longer directly proposes a production deployment.

When staging is ready, dispatch **Verify staging and propose production** on GitHub. Configure `STAGING_BASE_URL` on the `staging-verification` environment. The runner must reach that URL; private staging requires a self-hosted/approved VPC-connected runner instead of the default hosted runner. Set the repository variable `STAGING_RUNNER_LABEL` to that runner’s custom label (for example `orbit-vpc`); the workflow defaults to `ubuntu-latest` for externally reachable staging. The URL must use HTTPS except for localhost tests.

The verifier checks live gateway/catalog/orders build versions against the staged source commit, database-aware readiness, server-priced checkout, idempotent replay, persistent lookup and at least 100 successful catalog requests. It records measured p95 sample latency, not an invented performance score. It then creates time-bounded evidence referencing the exact desired-state digests.

The promotion helper rejects evidence older than 30 minutes, future timestamps, changed digests, missing service images, mutable tags, wrong live versions, failed checkouts, failed retries or request failures. Only after these checks does it copy the staged image references into the production overlay. Production-only resources and rollout settings remain intact. A separate reviewed production PR is required; no images are rebuilt.

The evidence age check runs when the PR is created. A PR left open can become stale: require a fresh verification run before merging a delayed production PR. Enforce this operationally or add a GitHub App/required check for your organization; the default GitHub token does not trigger new workflows on generated PRs. The workflow's checkout captures a candidate; later staging changes do not retroactively modify that evidence.

HTTP build-version checks plus desired-state digests rely on a trusted deployment controller. They do not independently attest the actual running pod image IDs. Confirm ArgoCD is Synced/Healthy and verify running image IDs/registry provenance for a stronger production policy. The JSON evidence is an auditable CI artifact, not a cryptographic attestation.

After merge, production independently runs ALB canaries and revision-specific catalog/checkout traffic gates. Promotion verification does not replace these production checks. A gateway abort restores stable routing; a Git revert remains the durable rollback. Backward-compatible orders/schema changes are necessary because services can be on mixed revisions.

Local tests exercise the verifier through real HTTP servers and PostgreSQL, including the production promotion decision. They also check that rejected evidence never changes the production manifest. Cloud endpoint verification and real ArgoCD/ALB execution require your deployed environments.
