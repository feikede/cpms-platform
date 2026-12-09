-- Minutenkurse. Werden nie geloescht (Backtest/Rekalibrierung braucht die Historie).
CREATE TABLE IF NOT EXISTS price_quote (
    symbol      text        NOT NULL,              -- Binance-Symbol, z. B. BTCUSDC
    minute      timestamptz NOT NULL,              -- Minute in UTC (abgerundet)
    bid         numeric     NOT NULL CHECK (bid > 0),
    ask         numeric     NOT NULL CHECK (ask >= bid),
    source      text        NOT NULL CHECK (source IN ('ticker', 'kline')),
    fetched_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, minute)
);
CREATE INDEX IF NOT EXISTS price_quote_minute_idx ON price_quote (minute);

-- Stundenwerte fuer Trend und Volatilitaet: Mid des letzten Minutenwerts je Stunde
CREATE OR REPLACE VIEW price_hourly AS
SELECT DISTINCT ON (symbol, date_trunc('hour', minute))
       symbol, date_trunc('hour', minute) AS hour, (bid + ask) / 2 AS close_mid, minute AS last_minute
FROM price_quote
ORDER BY symbol, date_trunc('hour', minute), minute DESC;

-- Protokoll der Laeufe (Ueberwachung: Luecken je Tag, Fehler)
CREATE TABLE IF NOT EXISTS fetch_log (
    id          bigserial PRIMARY KEY,
    job         text        NOT NULL,     -- fetch | backfill | recalibrate
    started_at  timestamptz NOT NULL,
    finished_at timestamptz,
    ok          boolean,
    rows_written integer    NOT NULL DEFAULT 0,
    message     text
);
