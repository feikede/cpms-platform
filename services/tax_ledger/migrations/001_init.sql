-- tax_ledger: Eingangsdaten sind append-only (NFR-01/02). Lots und Veraeusserungen sind abgeleitet und
-- werden deterministisch neu berechnet (NFR-03, AT-18).

CREATE TABLE IF NOT EXISTS raw_payloads (
    id          uuid PRIMARY KEY,
    received_at timestamptz NOT NULL DEFAULT now(),
    source      text NOT NULL,              -- CPMS | MANUAL | IMPORT
    payload     text NOT NULL,              -- unveraendert
    sha256      text NOT NULL               -- NFR-11
);

CREATE TABLE IF NOT EXISTS market_valuations (
    id                  uuid PRIMARY KEY,
    asset               text NOT NULL,
    valuation_timestamp timestamptz NOT NULL,
    price_eur           numeric,             -- NULL = fehlend (AT-15, NFR-13)
    price_source        text NOT NULL,
    conversion_path     text NOT NULL,
    valuation_method    text NOT NULL,       -- POINT_IN_TIME | MANUAL | FIAT
    source_timestamp    timestamptz,
    raw_rate            text,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS trade_executions (
    id               uuid PRIMARY KEY,
    exchange         text NOT NULL,
    account_id       text NOT NULL,
    trade_id         text NOT NULL,
    order_id         text,
    client_order_id  text,
    executed_at      timestamptz NOT NULL,
    ts_source        text,
    symbol           text NOT NULL,
    side             text NOT NULL CHECK (side IN ('BUY', 'SELL')),
    base_asset       text NOT NULL,
    quote_asset      text NOT NULL,
    base_quantity    numeric NOT NULL CHECK (base_quantity > 0),
    quote_quantity   numeric NOT NULL CHECK (quote_quantity >= 0),
    execution_price  numeric NOT NULL,
    fee_asset        text,
    fee_quantity     numeric NOT NULL DEFAULT 0,
    gross_value_eur  numeric,
    fee_value_eur    numeric,
    valuation_id     uuid REFERENCES market_valuations(id),
    fee_valuation_id uuid REFERENCES market_valuations(id),
    raw_payload_id   uuid REFERENCES raw_payloads(id),
    source           text NOT NULL DEFAULT 'CPMS',
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (exchange, trade_id),
    CONSTRAINT no_mock_trades CHECK (trade_id NOT LIKE 'MOCK-%')   -- MOCK-Fills nie (Rainer 2026-12-09)
);
CREATE INDEX IF NOT EXISTS te_time_idx ON trade_executions (executed_at);

CREATE TABLE IF NOT EXISTS asset_movements (
    id             uuid PRIMARY KEY,
    movement_type  text NOT NULL,
    asset          text NOT NULL,
    quantity       numeric NOT NULL,
    occurred_at    timestamptz NOT NULL,
    account_id     text NOT NULL,
    origin         text,
    destination    text,              -- bei INTERNAL_TRANSFER: Zielkonto
    reference      text,
    tx_hash        text,
    network        text,
    value_eur      numeric,           -- bei Zugang: Anschaffungskosten; sonst optional
    acquired_at    timestamptz,       -- bei Zugang mit historischem Anschaffungszeitpunkt
    note           text,
    source         text NOT NULL DEFAULT 'MANUAL',
    raw_payload_id uuid REFERENCES raw_payloads(id),
    recorded_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS am_time_idx ON asset_movements (occurred_at);

-- Abgeleitete Daten (werden bei jeder Neuberechnung ersetzt)
CREATE TABLE IF NOT EXISTS tax_lots (
    lot_id               text PRIMARY KEY,
    asset                text NOT NULL,
    account_id           text NOT NULL,
    acquired_at          timestamptz NOT NULL,
    acquisition_id       text NOT NULL,
    original_quantity    numeric NOT NULL,
    remaining_quantity   numeric NOT NULL,
    acquisition_cost_eur numeric NOT NULL,
    unit_cost_eur        numeric NOT NULL,
    acquisition_fee_eur  numeric NOT NULL DEFAULT 0,
    remaining_cost_eur   numeric NOT NULL,
    cost_missing         boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS tax_disposals (
    disposal_id          text PRIMARY KEY,
    trade_id             text NOT NULL,
    lot_id               text,
    asset                text NOT NULL,
    account_id           text NOT NULL,
    quantity             numeric NOT NULL,
    acquired_at          timestamptz,
    disposed_at          timestamptz NOT NULL,
    holding_period_days  integer,
    acquisition_cost_eur numeric NOT NULL,
    proceeds_eur         numeric NOT NULL,
    disposal_fee_eur     numeric NOT NULL,
    realized_pnl_eur     numeric NOT NULL,
    tax_relevant         boolean NOT NULL,
    tax_regime           text NOT NULL,
    tax_year             integer NOT NULL,
    calculation_version  text NOT NULL,
    kind                 text NOT NULL,      -- TRADE | FEE | NETWORK_FEE | ADJUSTMENT
    warning              text
);
CREATE TABLE IF NOT EXISTS calc_runs (
    id           bigserial PRIMARY KEY,
    run_at       timestamptz NOT NULL DEFAULT now(),
    calculation_version text NOT NULL,
    input_hash   text NOT NULL,
    result_hash  text NOT NULL,
    warnings     jsonb NOT NULL DEFAULT '[]'::jsonb
);
