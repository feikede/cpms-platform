-- CPMS Datenbank (Rolle cpms_app). Betraege als numeric, Zeiten als timestamptz (UTC).

CREATE TABLE IF NOT EXISTS signals (
    id              bigserial PRIMARY KEY,
    signal_id       text NOT NULL UNIQUE,
    received_at     timestamptz NOT NULL DEFAULT now(),
    signal_ts       timestamptz NOT NULL,
    symbol          text NOT NULL,              -- Base-Asset, z. B. ETH
    side            text NOT NULL CHECK (side IN ('LONG', 'SHORT')),
    strategy        text,
    basket_id       text,                       -- deprecated, nur gespeichert
    peers           jsonb,                      -- deprecated, nur gespeichert
    validation      text,
    ttl_sec         integer,
    metrics         jsonb,
    notes           text,
    status          text NOT NULL DEFAULT 'PENDING',   -- PENDING | ACCEPTED | REJECTED | NOOP
    reason_code     text,                       -- externer ReasonCode (CPOS-Liste)
    internal_reason text,                       -- z. B. BULL_TRAP:OVEREXTENDED, ASSET_LIMIT (nur intern)
    internal_detail text,
    decided_at      timestamptz,
    position_id     bigint,
    order_id        bigint,
    payload         jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS signals_status_idx ON signals (status, received_at);
CREATE INDEX IF NOT EXISTS signals_received_idx ON signals (received_at);

CREATE TABLE IF NOT EXISTS positions (
    id                 bigserial PRIMARY KEY,
    symbol             text NOT NULL,
    state              text NOT NULL,           -- ENTRY_PENDING | OPEN | EXIT_PENDING | CLOSED | CANCELLED | ERROR
    qty                numeric NOT NULL DEFAULT 0,
    cost_usdc          numeric NOT NULL DEFAULT 0,  -- Einstandswert der Restmenge inkl. Gebuehren
    avg_entry_price    numeric,
    initial_stop_price numeric,
    stop_price         numeric,
    stop_kind          text,
    high_water_price   numeric,
    r_unit             numeric NOT NULL DEFAULT 0,   -- Verlust bis Anfangsstop in USDC
    sigma_bar          numeric,                 -- S beim Einstieg
    realized_pnl       numeric NOT NULL DEFAULT 0,
    fees_usdc          numeric NOT NULL DEFAULT 0,
    exit_reason        text,
    entry_signal_id    text,
    params_version     integer NOT NULL DEFAULT 0,
    last_entry_at      timestamptz,
    last_minute        timestamptz,             -- zuletzt fuer Stops verarbeitete Kursminute
    dust_qty           numeric NOT NULL DEFAULT 0,
    opened_at          timestamptz,
    closed_at          timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
-- Je Coin hoechstens eine aktive Position (Rainer: Aufstocken statt zweiter Position)
CREATE UNIQUE INDEX IF NOT EXISTS positions_one_active ON positions (symbol)
    WHERE state IN ('ENTRY_PENDING', 'OPEN', 'EXIT_PENDING', 'ERROR');

CREATE TABLE IF NOT EXISTS position_events (
    id          bigserial PRIMARY KEY,
    position_id bigint NOT NULL REFERENCES positions(id),
    ts          timestamptz NOT NULL DEFAULT now(),
    source      text NOT NULL DEFAULT 'SYSTEM',
    event_type  text NOT NULL,
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS position_events_pos_idx ON position_events (position_id, id);

CREATE TABLE IF NOT EXISTS orders (
    id               bigserial PRIMARY KEY,
    client_order_id  text NOT NULL UNIQUE,
    exchange_order_id text,
    position_id      bigint REFERENCES positions(id),
    signal_id        text,
    symbol           text NOT NULL,
    side             text NOT NULL,
    order_type       text NOT NULL,
    intent           text NOT NULL,             -- ENTRY | TOPUP | EXIT_SIGNAL | EXIT_STOP | EXIT_MANUAL
    exit_reason      text,
    requested_quote  numeric,
    requested_base   numeric,
    limit_price      numeric,
    time_in_force_sec integer,
    status           text NOT NULL DEFAULT 'NEW',
    filled_base      numeric NOT NULL DEFAULT 0,
    filled_quote     numeric NOT NULL DEFAULT 0,
    avg_fill_price   numeric,
    fees             numeric NOT NULL DEFAULT 0,
    reject_reason    text,
    attempts         integer NOT NULL DEFAULT 0,
    last_error       text,
    next_attempt_at  timestamptz,
    sent_at          timestamptz,
    finalized        boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS orders_open_idx ON orders (finalized, status);

CREATE TABLE IF NOT EXISTS fills (
    fill_id          text PRIMARY KEY,
    order_id         bigint NOT NULL REFERENCES orders(id),
    exchange_trade_id text,
    ts               timestamptz,
    ts_source        text,
    base             numeric NOT NULL,
    price            numeric NOT NULL,
    quote            numeric NOT NULL,
    fee              numeric NOT NULL,
    fee_asset        text,
    fee_usdc         numeric NOT NULL DEFAULT 0,
    booked_at        timestamptz NOT NULL DEFAULT now()
);

-- Postausgang an tax_ledger: nur LIVE-Fills (MOCK nie - feste Regel, Rainer 2026-12-09)
CREATE TABLE IF NOT EXISTS outbox (
    id              bigserial PRIMARY KEY,
    kind            text NOT NULL,              -- TRADE_EXECUTION
    dedupe_key      text NOT NULL UNIQUE,       -- exchange:trade_id
    payload         jsonb NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    sent_at         timestamptz,
    attempts        integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error      text,
    dead            boolean NOT NULL DEFAULT false
);
ALTER TABLE outbox ADD CONSTRAINT outbox_no_mock CHECK (dedupe_key NOT LIKE '%:MOCK-%');

CREATE TABLE IF NOT EXISTS alerts (
    id           bigserial PRIMARY KEY,
    ts           timestamptz NOT NULL DEFAULT now(),
    severity     text NOT NULL,                 -- INFO | WARN | ERROR | CRITICAL
    code         text NOT NULL,
    message      text NOT NULL,
    context      jsonb,
    dedupe_key   text,
    acknowledged boolean NOT NULL DEFAULT false,
    ack_at       timestamptz
);
CREATE INDEX IF NOT EXISTS alerts_open_idx ON alerts (acknowledged, ts);

CREATE TABLE IF NOT EXISTS nav_snapshots (
    ts           timestamptz PRIMARY KEY,
    usdc_free    numeric NOT NULL,
    crypto_value numeric NOT NULL,
    nav          numeric NOT NULL,
    invested_pct numeric NOT NULL,
    drawdown_pct numeric NOT NULL,
    risk_used    numeric NOT NULL
);

-- Zustand als Schluessel/Wert (risk_state, Heartbeat, Konto, Marktzustand, Sperren ...)
CREATE TABLE IF NOT EXISTS kv (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS control_commands (
    id         bigserial PRIMARY KEY,
    command    text NOT NULL,                   -- FLATTEN_ALL | FLATTEN_SYMBOL | RECONCILE
    symbol     text,
    status     text NOT NULL DEFAULT 'PENDING',
    created_at timestamptz NOT NULL DEFAULT now(),
    done_at    timestamptz,
    result     text
);

-- Versionierte Risikoparameter (Rekalibrierung alle 48 h schreibt hier mit Rolle cpms_recal)
CREATE TABLE IF NOT EXISTS risk_params (
    version    serial PRIMARY KEY,
    valid_from timestamptz NOT NULL DEFAULT now(),
    params     jsonb NOT NULL,
    source     text NOT NULL DEFAULT 'manual',  -- manual | recalibration
    report     jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Stuendlicher Marktzustand (T, S je Coin) zur Nachvollziehbarkeit
CREATE TABLE IF NOT EXISTS market_state (
    hour      timestamptz NOT NULL,
    symbol    text NOT NULL,
    sigma_h   numeric,
    S         numeric,
    trend_t   numeric,
    PRIMARY KEY (hour, symbol)
);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cpms_recal') THEN
    GRANT USAGE ON SCHEMA public TO cpms_recal;
    GRANT SELECT, INSERT ON risk_params TO cpms_recal;
    GRANT USAGE ON SEQUENCE risk_params_version_seq TO cpms_recal;
    GRANT SELECT ON signals TO cpms_recal;
  END IF;
END $$;
