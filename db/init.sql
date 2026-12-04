-- Aptos P3 Promotion & Pricing Engine schema

CREATE TABLE IF NOT EXISTS rule_sets (
    version      INTEGER PRIMARY KEY,
    rules        JSONB NOT NULL,
    checksum     TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('draft', 'published')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS active_version (
    id      INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    version INTEGER NOT NULL REFERENCES rule_sets(version)
);

CREATE TABLE IF NOT EXISTS quotes (
    id          TEXT PRIMARY KEY,
    version     INTEGER NOT NULL REFERENCES rule_sets(version),
    request     JSONB NOT NULL,
    total_minor BIGINT NOT NULL,
    result      JSONB NOT NULL,
    trace_hash  TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orders (
    id          TEXT PRIMARY KEY,
    quote_id    TEXT NOT NULL UNIQUE REFERENCES quotes(id),
    customer_id TEXT NOT NULL,
    version     INTEGER NOT NULL REFERENCES rule_sets(version),
    status      TEXT NOT NULL CHECK (status IN ('reserved', 'confirmed', 'cancelled')),
    total_minor BIGINT NOT NULL,
    result      JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS promo_claims (
    customer_id TEXT NOT NULL,
    rule_id     TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('reserved', 'consumed', 'released')),
    order_id    TEXT NOT NULL,
    claimed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    hold_until  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (customer_id, rule_id)
);

CREATE INDEX IF NOT EXISTS idx_quotes_created_at ON quotes (created_at);
CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders (customer_id);

-- Seed initial empty v1 rule set so replicas start cleanly
INSERT INTO rule_sets (version, rules, checksum, status, published_at)
VALUES (1, '[]'::jsonb, 'seed-v1', 'published', now())
ON CONFLICT (version) DO NOTHING;

INSERT INTO active_version (id, version)
VALUES (1, 1)
ON CONFLICT (id) DO NOTHING;
