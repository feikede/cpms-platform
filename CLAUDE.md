# CLAUDE.md – Arbeitsanweisung für Claude in diesem Repository

Du arbeitest mit **Rainer** an **CPMS** (Crypto Position Management System). Rainer schreibt Deutsch; antworte auf Deutsch.
Dieses Repo entstand aus einer Konzeptphase in einem anderen Claude-Projekt. Alles Wissen daraus steht in `docs/`.
Lies vor größeren Änderungen: `docs/decisions.md` (verbindlich), `docs/status.md` (was fertig ist, was Stub ist),
und den passenden Abschnitt in `docs/fachkonzept.md` bzw. `docs/risikokonzept.md`.

## Worum es geht

CPMS nimmt Kaufsignale (von CSIG) über eine REST-API an, prüft sie gegen Risikoparameter (Trend aus BTC, Volatilität,
Positionsgrößen, Bullenfallen-Gate), kauft über den Execution-Service **CEXE** an **Binance gegen USDC**, führt je Coin
eine Position mit nachgezogenem Stop und verkauft bei Bruch. Fills gehen (nur im LIVE-Modus) an den Steuer-Service
**tax_ledger** (EUR, FIFO, § 23 EStG). Kurse holt ein eigener cron-Job minütlich von Binance in PostgreSQL.

## Feste Regeln (nicht ohne Rainer ändern)

1. **Name:** Das System heißt **CPMS**, nie „CPOS“ (alter Name, kommt nur noch in `specs/cpos_openapi.yml`, der CEXE-Spec, Metriknamen `cpos_*` und dem Netz-Alias `cpos-api` vor).
2. **Externe API = CPOS-API** (`specs/cpos_openapi.yml`), **nicht erweitern**. Interne Ablehnungsgründe (z. B. `BULL_TRAP`) nach außen auf vorhandene ReasonCodes abbilden. Baskets nur deprecated.
3. **MOCK-Fills gehen nie an tax_ledger.** Kein Schalter, keine Ausnahme. Die doppelte Absicherung (CPMS-Outbox nur bei LIVE + DB-Constraint; tax_ledger 422 + DB-Constraint) nicht abbauen.
4. **BNB nie handeln**, nur Mindestbestand überwachen und Hinweis geben.
5. **Geld = `Decimal`**, nie `float`. Zeiten UTC mit `Z`.
6. **Keine Secrets ins Repo.** Nur `*.env.example`. Binance-Schlüssel nur in `cexe.env` auf dem Server.
7. CEXE-Vertrag: `client_order_id` ist der Idempotenzschlüssel; 4xx nie wiederholen, 5xx mit Backoff; Timeouts nur per `GET /orders/{id}` klären. CEXE 1.1.0 bleibt abwärtskompatibel zu 1.0.0.
8. CPMS-Worker läuft genau einmal. Kursabruf bleibt ein eigener Prozess (keine Kurslücken bei CPMS-Deploys).

## Aufbau

```text
libs/common/            cpms_common: config, decimals, timeutil, symbols, db, migrate, quotes (QuoteReader), testing
services/postgres/      Init: Rollen + DBs quotes, cpms, tax_ledger, cexe
services/nginx/         Proxy hinter dem Host-Apache (127.0.0.1:8088)
services/quotes_job/    fetch-quotes (minütlich), backfill-gaps, recalibrate (STUB)
services/quotes_api/    lesende Kurs-API (/prices wie alte quotes_openapi.yml), Port 8097
services/cexe/          Execution-Service 1.1.0, LIVE (Binance) / MOCK, Port 8099
services/csig/          Signalrahmen + System RANDOM, sendet an cpos-api:8098
services/cpms/          api/ (CPOS-API, 8098), worker/, risk/, stops/, execution/, reconcile/, outbox/
services/tax_ledger/    Steuer-API (FIFO, EUR), Port 8000
services/tax_ledger_ui/ Web-UI für manuelle Buchungen, Port 8001
specs/                  OpenAPI-Specs (cpos, cexe 1.0.0 + 1.1.0, quotes, tax_ledger) und tax_ledger-Anforderungen
docs/                   fachkonzept, risikokonzept, decisions, status, betrieb, entwicklung
tests/e2e/              Gesamttest RANDOM gegen MOCK
deploy/                 network.sh, deploy.sh, backup.sh, apache/
```

Fachliche Parameter (Startwerte aus dem Risikokonzept) stehen in `services/cpms/src/cpms/params.py` und versioniert in
der Tabelle `cpms.risk_params`. Technische Einstellungen kommen aus Umgebungsvariablen (`settings.py` je Service).

## Arbeiten

- Tests: `python -m pytest` im Repo-Root (PostgreSQL lokal nötig, siehe `docs/entwicklung.md`); ohne DB `python -m pytest -m "not db and not e2e"`.
  Nach Änderungen an cpms, cexe oder csig immer auch `tests/e2e` laufen lassen.
- Schemaänderungen nur als neue Datei `services/<svc>/migrations/NNN_*.sql`, nie bestehende ändern.
- Neue Entscheidungen von Rainer in `docs/decisions.md` mit Datum eintragen; Fortschritt und neue Stubs in `docs/status.md`.
- Wenn Konzept und Code abweichen: nachfragen, nicht still eines von beiden anpassen.
- Offene Punkte und Stubs: `docs/status.md`, Abschnitt „Stubs und offene Punkte“. Größter offener Block: Rekalibrierung per Backtest.
