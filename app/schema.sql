-- Additive migration, serialized with a PostgreSQL advisory transaction lock.
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY,
    idempotency_key UUID UNIQUE NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    items JSONB NOT NULL CHECK (jsonb_typeof(items) = 'array'),
    total_cents INTEGER NOT NULL CHECK (total_cents > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO schema_migrations(version) VALUES (1) ON CONFLICT DO NOTHING;

-- Migration 2: committed order and delivery intent share one database transaction.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS fulfillment_status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS fulfilled_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS outbox (
    id UUID PRIMARY KEY,
    order_id UUID NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_until TIMESTAMPTZ,
    lease_token UUID,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(available_at, created_at) WHERE published_at IS NULL;
CREATE TABLE IF NOT EXISTS consumer_receipts (
    event_id UUID PRIMARY KEY REFERENCES outbox(id) ON DELETE CASCADE,
    order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Backfill existing demo orders once. Large production tables need a separate bounded backfill.
INSERT INTO outbox(id, order_id, payload)
SELECT id, id, jsonb_build_object('event_id', id::text, 'order_id', id::text, 'type', 'order.confirmed', 'schema_version', 1)
FROM orders ON CONFLICT (order_id) DO NOTHING;
INSERT INTO schema_migrations(version) VALUES (2) ON CONFLICT DO NOTHING;

-- Migration 3: protect inserts from older API replicas during a rolling upgrade.
CREATE OR REPLACE FUNCTION orbit_record_order_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO outbox(id,order_id,payload)
    VALUES (NEW.id,NEW.id,jsonb_strip_nulls(jsonb_build_object(
        'event_id',NEW.id::text,'order_id',NEW.id::text,'type','order.confirmed','schema_version',1,
        'correlation_id',nullif(current_setting('orbit.correlation_id',true),''))))
    ON CONFLICT (order_id) DO NOTHING;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS orbit_order_outbox ON orders;
CREATE TRIGGER orbit_order_outbox AFTER INSERT ON orders
FOR EACH ROW EXECUTE FUNCTION orbit_record_order_event();
INSERT INTO schema_migrations(version) VALUES (3) ON CONFLICT DO NOTHING;
