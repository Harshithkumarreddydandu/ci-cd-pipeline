# Event-driven order fulfillment

Checkout and fulfillment are separate operations. The API confirms an order immediately after committing both the order and its `order.confirmed` outbox record. A database trigger enforces this even for older API writers. A fourth service publishes committed records to Amazon SQS and consumes deliveries to update fulfillment state. Local development uses a persistent ElasticMQ SQS-compatible broker; production uses managed SQS and a DLQ from Terraform.

```mermaid
sequenceDiagram
  participant U as Browser
  participant O as Orders API
  participant DB as PostgreSQL
  participant W as Worker
  participant Q as SQS
  U->>O: Checkout + idempotency key
  O->>DB: BEGIN: insert order + outbox event
  DB-->>O: COMMIT
  O-->>U: Confirmed / fulfillment pending
  W->>DB: Claim event using SKIP LOCKED + lease token
  W->>Q: Send immutable event ID
  Q-->>W: Accepted
  W->>DB: Mark published only if lease token still matches
  W->>Q: Receive delivery
  W->>DB: BEGIN: insert unique receipt + fulfill order
  DB-->>W: COMMIT
  W->>Q: Delete delivery receipt
  U->>O: Read order
  O-->>U: Fulfilled + stable fulfillment timestamp
```

## Guarantees and failure boundaries

- **Atomic delivery intent:** an order and its outbox record share one PostgreSQL transaction. A failed outbox insert rolls the order back. An SQS outage does not prevent checkout because the API never calls SQS.
- **Concurrent publishers:** `FOR UPDATE SKIP LOCKED` selects an available event. A 30-second lease is committed before the network call. Another worker can reclaim an expired lease. A token check fences a stale publisher from marking someone else's lease complete.
- **Retry after uncertain send:** sending can succeed before a connection fails or the worker dies. The event remains retryable and may be published twice. Failed sends use bounded exponential delay, not a database lock held over network I/O.
- **Idempotent consumption:** a unique event receipt and the fulfillment update commit together. Replayed or concurrently delivered events cannot repeat the database effect or change the original fulfillment timestamp.
- **Acknowledgement after commit:** the queue message is deleted only after the database commit. A lost delete acknowledgement causes replay, which the durable receipt makes harmless. This is at-least-once messaging with idempotent database effects, not an exactly-once transport claim.
- **Poison handling:** invalid schema, uncommitted/unknown event IDs and failed processing are not acknowledged. Visibility timeouts cause retries; the source queue's redrive policy sends exhausted messages to the DLQ after three receives. Valid unrelated messages can still be processed.
- **Correlation:** the originating HTTP request UUID is carried into new events and included in publish/fulfillment JSON logs. Legacy migration backfill events may not have that field.

No payment, external shipment or email is performed. If future fulfillment calls an external provider, that provider also needs a stable idempotency key or a reconciliation protocol; a PostgreSQL receipt alone cannot atomically protect an unrelated API call.

## Run and inspect

```sh
make up
make events-smoke PYTHON=/tmp/orbit-gitops-venv/bin/python
make events-chaos PYTHON=/tmp/orbit-gitops-venv/bin/python
```

The storefront shows pending/fulfilled order state and live outbox, queue and DLQ signals. `GET /api/events` proxies the worker snapshot. Grafana at localhost:3000/d/orbit has 15 panels, including outbox backlog/age, throughput, duplicate deliveries, worker health and dead letters. Prometheus scrapes all four application services.

`events-chaos` is local-only. It stops the broker, proves checkout/replay remain available, restores the broker, waits for fulfillment, publishes a duplicate and verifies one receipt, then injects a uniquely tracked unsupported message and observes redrive to DLQ. It removes only its own injected DLQ message and restores the queue's visibility setting. It does not purge unrelated messages or orders. Short drills need not last long enough to fire the duration-based alert rules.

## Operational recovery

1. Inspect worker logs, `outbox_pending_events`, `outbox_oldest_pending_seconds`, dependency readiness and queue/DLQ counts.
2. For a broker outage, restore connectivity/IAM; committed outbox records retry automatically after their delay/lease expires. Do not manually insert replacement orders or change event IDs.
3. For a DLQ message, preserve the payload and event ID, determine whether the consumer or schema is wrong, and deploy a compatible repair. Use an authorized operator to redrive reviewed valid messages from the DLQ; this is deliberately not an unauthenticated public web action. The worker IAM role cannot delete/redrive DLQ messages.
4. Verify that the original order becomes fulfilled and only one consumer receipt exists. A duplicate delivery counter is evidence of safe replay, not proof that transport duplicates never occurred.
5. During credential rotation, restart both orders and worker after the ExternalSecret refreshes; both read DB credentials through environment variables.

Local broker messages persist in a named volume. PostgreSQL persists outbox/receipts independently. A source queue that permanently loses an already-published message is outside the outbox's normal retry boundary: the publisher has recorded acceptance. Managed SQS durability, retention, DLQ monitoring and reconciliation are therefore important. Do not advertise total-loss recovery based only on container restart tests.

## Cloud integration

Terraform provisions encrypted source/DLQ queues, explicit retention, a 30-second visibility timeout, a three-receive redrive policy, source-restricted DLQ redrive permission and a CloudWatch dead-letter alarm. The worker gets a namespace/service-account-bound IAM role with access to its source queue and read-only DLQ attributes. No local test access keys are configured in cloud overlays.

The generated cloud overlay mounts the RDS CA into orders and worker, injects queue URLs/region and annotates the worker ServiceAccount with the Terraform-created role. The local Kubernetes overlay instead deploys a persistent SQS-compatible broker. Production worker replicas are fixed at two; queue-driven autoscaling is not implemented. CPU autoscaling for gateway/catalog/orders remains independent.

Release tooling now requires all four image digests. Staging verification checks the live worker version, waits for the new order to become fulfilled, and rejects unhealthy queue telemetry/dead letters before proposing production. This extends, rather than replaces, independent production gateway canary checks.

## Migration and backup

Migration 2 adds fulfillment fields, outbox records and consumer receipts, and backfills existing demo orders. Migration 3 enforces event insertion through an AFTER INSERT database trigger, so older API replicas also create delivery intent during rolling upgrades. New writers set a transaction-local correlation UUID; confirmation event IDs use the stable order UUID. Startup serializes migrations with a PostgreSQL advisory lock. The backfill is appropriate for this small lab; large production tables need a separate bounded migration job.

`make restore-drill` pauses both order and worker writers, restores into a separate temporary PostgreSQL container and compares orders, outbox rows and consumer receipts. Retained queue messages may refer to already-processed events after a database restore; preserve event IDs and test replay/reconciliation as part of an actual disaster-recovery plan.

References: [AWS SQS visibility and duplicate delivery](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html), [AWS transactional outbox pattern](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html), [ElasticMQ implementation](https://github.com/softwaremill/elasticmq).
