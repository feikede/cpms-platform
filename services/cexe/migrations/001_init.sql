CREATE TABLE IF NOT EXISTS orders (
    client_order_id   text PRIMARY KEY,
    mode              text NOT NULL CHECK (mode IN ('LIVE', 'MOCK')),
    request_hash      text NOT NULL,
    request           jsonb NOT NULL,
    product_id        text NOT NULL,
    side              text NOT NULL,
    type              text NOT NULL,
    status            text NOT NULL,
    exchange_order_id text,
    filled_base       numeric NOT NULL DEFAULT 0,
    filled_quote      numeric NOT NULL DEFAULT 0,
    avg_fill_price    numeric,
    fees              numeric NOT NULL DEFAULT 0,
    fees_by_asset     jsonb NOT NULL DEFAULT '{}'::jsonb,
    reject_reason     text,
    fill_after        timestamptz,          -- nur MOCK: verzoegerte Ausfuehrung (Fehlerinjektion)
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS orders_created_idx ON orders (created_at);

CREATE TABLE IF NOT EXISTS fills (
    fill_id           text PRIMARY KEY,
    client_order_id   text NOT NULL REFERENCES orders(client_order_id),
    exchange_trade_id text,
    ts                timestamptz,
    ts_source         text,                 -- EXCHANGE | CEXE_RECEIVED
    base              numeric NOT NULL,
    price             numeric NOT NULL,
    quote             numeric NOT NULL,
    fee               numeric NOT NULL,
    fee_asset         text
);
CREATE INDEX IF NOT EXISTS fills_order_idx ON fills (client_order_id);

-- Unveraenderte Boersenantworten (MOCK: simulierte Antwort mit Kennzeichnung), je mit SHA-256
CREATE TABLE IF NOT EXISTS raw_responses (
    id              bigserial PRIMARY KEY,
    client_order_id text NOT NULL,
    received_at     timestamptz NOT NULL DEFAULT now(),
    endpoint        text NOT NULL,
    payload         text NOT NULL,
    sha256          text NOT NULL
);
CREATE INDEX IF NOT EXISTS raw_order_idx ON raw_responses (client_order_id);

-- Simuliertes Konto des MOCK-Modus
CREATE TABLE IF NOT EXISTS mock_balances (
    asset  text PRIMARY KEY,
    amount numeric NOT NULL CHECK (amount >= 0)
);
CREATE SEQUENCE IF NOT EXISTS mock_trade_seq;
