# Entscheidungen (Rainer)

Verbindliche Vorgaben aus der Konzeptphase (Claude-Projekt, 2026-12-06 bis 2026-12-09).
Wenn Code oder Konzept davon abweicht, gilt diese Liste, bis Rainer etwas anderes entscheidet.
Neue Entscheidungen bitte hier mit Datum ergänzen.

## Name und Schnittstellen

| Datum | Entscheidung |
| --- | --- |
| 2026-12-07 | Das System heißt **CPMS**. „CPOS“ war ein früherer Versuch und taucht nur noch in alten Specs auf (`cpos_openapi.yml`, CEXE-Spec). Neuen Code, Doku und Logs nie „CPOS“ nennen. Ausnahme: technische Bezeichner, die die alte API vorgibt (Metriknamen `cpos_*`, Netz-Alias `cpos-api`). |
| 2026-12-07 | CPMS bietet nach außen **dieselbe REST-API wie CPOS** (`specs/cpos_openapi.yml`, 1.0.0). Signale kommen von CSIG über `POST /v1/signals`. |
| 2026-12-07 | **Baskets** werden in CPMS nur als *deprecated* gekennzeichnet, nicht weiter ausgearbeitet. Keine Ersatzsperre für die Spiegelsignal-Sperre. |
| 2026-12-08 | **CPOS-API nicht erweitern.** Interne Gründe (BULL_TRAP, Untergründe) nur intern protokollieren; nach außen ein vorhandener ReasonCode: `THIN_BOOK → SPREAD_TOO_WIDE`, sonst `LOW_CONVICTION`. Kein `reason_detail`. |

## Handel, Kapital, Positionen

| Datum | Entscheidung |
| --- | --- |
| 2026-12-06 | Handel an **Binance gegen USDC**, ausschließlich über den Execution-Service **CEXE** (REST, Port 8099). CPMS spricht nie direkt mit der Börse. |
| 2026-12-06 | **Startkapital 5.000 USDC.** |
| 2026-12-06 | Ziel **3–5 Trades/Tag**, je Trade **30–300 bps netto**, Haltedauer **6–18 h**. |
| 2026-12-07 | **BTC ist handelbar** (abweichend von der alten CPOS-Spec). **BNB nie**: der BNB-Bestand zahlt die Binance-Gebühren. BNB wird nicht als Position geführt, nur der Mindestbestand überwacht. |
| 2026-12-08 | Fällt BNB unter den Mindestbestand, gibt CPMS **nur einen Hinweis** (Alert `BNB_LOW`). Rainer kauft BNB selbst nach. |
| 2026-12-07 | **Eine Position je Symbol**, Aufstocken erlaubt. **SHORT-Signal = vollständige Auflösung** der Position. |
| 2026-12-08 | Aufstocken bis **max. 30 % der Equity als Bestand je Asset** (ca. 8 handelbare Assets). **Dust-Limit** beachten: Reste unter dem Binance-Mindestorderwert sind nicht verkaufbar und werden als Dust geführt. |

## Risiko und Stops

| Datum | Entscheidung |
| --- | --- |
| 2026-12-06 | **Kaufvolumen und Stops trendabhängig**, Trend T aus **BTC**; Stops zusätzlich **volatilitätsabhängig** (S je Coin). |
| 2026-12-06 | Stops werden nachgezogen (**Trailing**), bei Bruch Verkauf über CEXE. Minutentakt reicht. |
| 2026-12-06 | **Crash-Notbremse (RISK_OFF)** zieht nur die Stops eng, **kein Sofortverkauf**. |
| 2026-12-06 | Im **starken Abwärtstrend** (T ≤ −0,6) **keine neuen Positionen**. |
| 2026-12-06 | Wesentliche Parameter **alle 48 h per Backtest rekalibrieren** (Signale der letzten 30 Tage). |
| 2026-12-08 | **Bullenfallen-Gate**: verdächtige Kaufsignale werden **nur verworfen** (intern `BULL_TRAP` mit Untertyp), kein Warten auf Bestätigung. |
| 2026-12-26 | **Gewinnsicherung in festen Prozent**: ab +1 % Höchstgewinn hält der Stop mindestens die Hälfte davon (Backtest, siehe `docs/status.md`). |
| 2026-12-26 | **Nachkauf nur, wenn der Stop auf den neuen Break-even passt** (sonst Ablehnung, nach außen `RISK_BUDGET`, intern `TOPUP_BREAKEVEN`). |
| 2026-12-27 | **`RiskParams.version` pflegt Rainer selbst** (Start mit 1): Codewerte werden nur zusammen mit `version` geändert. |

## Kurse

| Datum | Entscheidung |
| --- | --- |
| 2026-12-06 | Kursversorgung ersetzt die alte Crypto Prices API (Coinbase): **eigener Abrufprozess per cron** holt **minütlich bid/ask gegen USDC von Binance** in PostgreSQL. CPMS liest nur aus der DB. Getrennt, damit CPMS-Deploys keine Kurslücken erzeugen. |
| 2026-12-06 | **Minutenkurse dauerhaft halten**, Erst-Backfill **180 Tage** (mindestens 90). |
| 2026-12-08 | Der Kursabruf holt **immer auch EURUSDC** (für die steuerliche Bewertung). BNBUSDC wird ebenfalls immer geholt (Gebührenbewertung). |
| 2026-12-09 | **quotes-api**: eigener, nur lesender Container an DB `quotes` mit der Schnittstelle der alten `/prices` (`specs/quotes_openapi.yml`), Binance-Daten inkl. EUR, CORS für die App-Domain, hinter dem Proxy, unabhängig von CPMS-Deploys. |

## Steuer (tax_ledger)

| Datum | Entscheidung |
| --- | --- |
| 2026-12-08 | Steuerliche Auswertung (EUR, FIFO, Jahresbericht) macht der **eigene Service tax_ledger** (Anforderungen `specs/tax_ledger_req.docx` / `.md`). CPMS rechnet selbst nur in USDC und **meldet jeden Fill** an dessen API (idempotent, über einen Postausgang/Outbox). |
| 2026-12-08 | Manuelle Buchungen (Einzahlungen, Auszahlungen, BNB-Nachkäufe) über eine eigene tax_ledger-API **mit UI** (`tax_ledger_ui`). |
| 2026-12-09 | **MOCK-Fills dürfen nie an tax_ledger.** Feste Regel, **kein Schalter**. Doppelt abgesichert: CPMS stellt nur im LIVE-Modus in die Outbox (plus DB-Constraint gegen `MOCK-`-IDs), tax_ledger lehnt `MOCK-`-Trade-IDs mit 422 ab (plus DB-Constraint). |

## CEXE und CSIG

| Datum | Entscheidung |
| --- | --- |
| 2026-12-08 | CEXE wird **abwärtskompatibel auf 1.1.0** erweitert: `fills[].fee_asset`, `fills[].exchange_trade_id`, `fills[].quote`, `fills[].ts` immer Börsenzeit + `ts_source`, `fees_by_asset`, `GET /orders/{id}/raw` mit SHA-256. Das alte CPOS muss mit 1.1.0 weiterlaufen. |
| 2026-12-06 | CEXE-Vertrag: `client_order_id` = Idempotenzschlüssel; 4xx kein Retry, 5xx Retry mit Backoff; Timeout nur per `GET /orders/{id}` klären; nur `MARKET` und `LIMIT_IOC`, keine Stop-Orders. |
| 2026-12-09 | CEXE und CSIG werden **im Monorepo neu gebaut**. CEXE hat einen **MOCK-Modus**: aktueller Kurs aus der Kurs-DB + 1–5 bps Slippage. Modus wird beim Start fest gesetzt. |
| 2026-12-09 | **CSIG** ist ein Rahmen, der Signalsysteme periodisch aufruft (Standard 1 min), jedes mit eigener Instrumentenliste. Erstes System **RANDOM**, Wahrscheinlichkeit je Instrument und Minute Standard **2/1440**. |
| 2026-12-09 | **Erster Gesamttest: RANDOM gegen MOCK.** |
| 2026-12-09 | CSIG läuft auf demselben Host in `cpms-net` und schickt Signale direkt an `cpos-api:8098`. `/cpms/v1/signals` ist von außen gesperrt. |

## Betrieb und Deployment

| Datum | Entscheidung |
| --- | --- |
| 2026-12-09 | **Eine PostgreSQL-Instanz im Container**, je Service eigene DB und Rolle (`cpms`, `quotes`, `tax_ledger`, `cexe`). Gemeinsamer DB-Ausfallpunkt bewusst akzeptiert. Kein Host-Port. |
| 2026-12-09 | Externes Docker-Netz **`cpms-net`**, **je Service ein eigenes Compose-File**. Nur der Proxy ist nach außen erreichbar. |
| 2026-12-09 | Host: **Apache2 auf 80/443** (mehrere Domains) macht TLS und leitet per Pfad (`/cpms/`, `/quotes/`, `/tax/`) an den NGINX-Container auf `127.0.0.1:8088`. Firewall nur **80, 443, 22 (SSH)**. Anmeldung für tax-UI und `/cpms/v1/control/` am Apache (Konzeptvorschlag). |
| 2026-12-31 | **LIVE-Start am 2027-01-01 mit RANDOM und TREND**: beide Signalsysteme kaufen mit echtem Geld, `csig.yaml` bleibt unverändert. |
| 2026-12-18 | CSIG: zweites System **TREND** (Trendfolge, `basket_id: TREND`, `name: trend_pb`), Instrumente BTC, ETH, SOL, AVAX, UNI, HYPE, LINK, DOGE, LTC. Den **Ausstieg steuert CPMS**, TREND sendet keine SHORT-Signale. „0,3 bis 1,5 % in 2 bis 8 h“ ist nur Maßstab zur Kalibrierung der Signal-Logik. RANDOM läuft während des Tests weiter. |
| 2026-12-13 | CSIG: **`basket_id` in `csig.yaml`** = Gruppe von Signalsystemen (z. B. RANDOM), `name` = Ausprägung (z. B. random60). CSIG sendet `basket_id` im `POST /v1/signals` mit (vorhandenes, deprecated Feld, API unverändert); CPMS speichert es nur, keine Basket-Logik. Fehlt `basket_id`, gilt `name`. |
| 2026-12-09 | **Monorepo** in PyCharm, Deploy per Git: Tag auschecken, `compose build`, dann `compose up -d` (`make deploy SERVICE=… TAG=…`). |
