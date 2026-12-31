# Umsetzungsstand

Stand 2026-12-31 (CPMS 0.1.6; 0.1.0 war die erste Implementierung aus der Konzeptphase).
Leitlinie: lieber lauffähig und getestet als vollständig. Was fehlt, ist unten als Stub/TODO aufgeführt.

## Testlage

`python -m pytest` im Repo-Root (lokales PostgreSQL nötig, siehe `docs/entwicklung.md`): alle Tests grün,
einschließlich des Gesamttests `tests/e2e/test_random_vs_mock.py` (RANDOM gegen MOCK, 6 h simulierte Zeit
mit Crash in ETH/SOL, Worker-Neustart, verlorene CEXE-Antworten, Abgleich und leerer Postausgang am Ende).
Ohne PostgreSQL werden die DB-Tests übersprungen (`make test-unit`).

## Änderungen 2026-12-31 (vor dem ersten LIVE-Lauf)

- **`RiskParams.version` = 1** (bisher 0). Rainer erhöht den Wert bei jeder Änderung der Codewerte.
- **CEXE LIVE: Limitpreis auf das Preisraster der Börse gerundet** (`tickSize` aus `exchangeInfo`). CPMS sendet
  `ask × 1,003` mit bis zu 8 Nachkommastellen; Binance lehnt solche Preise ab (`PRICE_FILTER`), und CPMS hätte das
  Produkt danach dauerhaft gesperrt. Im MOCK fiel das nicht auf. Fehlen die Filter (Binance beim Start nicht
  erreichbar), meldet `/ready` das und lädt sie nach; bis dahin kauft CPMS nicht.
- **CEXE LIVE: verlorene Orders.** Kennt Binance eine Order 60 s nach dem Anlegen weder unter `GET /order` noch in
  `allOrders`, meldet CEXE sie als `EXPIRED` ohne Fill; CPMS verkauft dann mit neuer ID nach. Im Zweifel bleibt sie
  `SUBMITTED`. Einen Endstatus meldet CEXE erst, wenn alle Fills vorliegen (sonst wäre doppelt verkauft worden).
- **Dashboard** startet mit 1 Tag statt 7 Tagen.

## Änderungen 0.1.6 (2026-12-26)

- **Gewinnsicherung:** Ab +1 % Höchstgewinn hält der Stop mindestens die Hälfte davon (`profit_lock_at`,
  `profit_lock_keep`). Stop-Art und Ausstiegsgrund bleiben `TRAILING` / `TRAILING_STOP`.
- **Nachkauf nur mit Stop auf dem neuen Break-even** (`topup_require_breakeven`, `topup_min_gap`). Passt er nicht,
  wird das Signal abgelehnt: außen `RISK_BUDGET`, intern `TOPUP_BREAKEVEN`. Nach dem Nachkauf ist die Stop-Art
  `BREAKEVEN`.
- Keine Migration, API unverändert. Abschalten über `risk_params`: `profit_lock_at` = 0,
  `topup_require_breakeven` = false. Beide Regeln gelten nach dem Deploy auch für offene Positionen.
- **Backtest** (1 Jahr Binance-Minutenkurse): Trefferquote TREND 50 → 59 %, RANDOM 49 → 57 %. Das Ergebnis bleibt
  negativ (TREND rund −0,21 % je Trade nach Kosten) und ist nicht nachweisbar besser als vorher. Vor Echtgeld
  müssen die Einstiege besser werden (Stub 12).

## Änderungen 0.1.5 (2026-12-18)

- **CSIG: neues Signalsystem TREND** (`services/csig/src/csig/systems/trend_system.py`, `kind: trend`).
  Trendfolge: Kaufsignal bei stabilem Aufwärtstrend, Einstieg nach kleinem Rücksetzer, je Trendphase und
  Coin höchstens ein Signal, keine SHORT-Signale. Regeln und Startwerte im Fachkonzept, Abschnitt CSIG.
  In `csig.yaml` als `TREND/trend_pb` für BTC, ETH, SOL, AVAX, UNI, HYPE, LINK, DOGE, LTC eingetragen und
  aktiv; RANDOM läuft unverändert weiter.
- Tests: `services/csig/tests/test_trend.py` mit erzeugten Kursreihen (stabiler Trend, Seitwärts, zappeliger
  Anstieg, Überdehnung, fallender BTC, zwei Trendphasen, Neustart, veralteter Kurs) und ein Lauf gegen die
  echte Kurs-DB.
- **Offen:** Die Startwerte sind nicht kalibriert. Vor dem Einsatz mit echtem Geld TREND auf der Kurshistorie
  nachspielen (Maßstab: 0,3 bis 1,5 % in 2 bis 8 h, 3 bis 6 Signale am Tag). Siehe Stub 12 unten.

## Änderungen 0.1.4 (2026-12-16)

- **`GET /v1/config` lieferte 500** (`Out of range float values are not JSON compliant: inf`). Ursache: die
  letzte Stufe von `k_steps` hat die Obergrenze `Decimal("Infinity")`; FastAPI wandelt Decimal in Listen zu
  float, Starlette lehnt `inf` ab. Jetzt gibt `/v1/config` alle Dezimalwerte von `risk_params` als Strings aus,
  auch in Listen (`k_steps`, `trend_weights`); die offene Obergrenze erscheint als `"Infinity"`, so wie sie in
  `risk_params` gespeichert ist. Die Ausgabe lässt sich mit `params.from_dict` wieder einlesen (Sicherung).
  Geändert: `trend_weights` kommt jetzt als `["0.45", "0.35", "0.2"]` statt als Zahlen. `r_base` unverändert.
- **Sicherheitsnetz für alle Endpunkte:** Die API rendert JSON mit einer eigenen Antwortklasse, die
  `inf`/`-inf`/`nan` durch `null` ersetzt, statt mit 500 abzubrechen.
- **`POST /v1/signals` mit `Infinity`/`NaN` in `metrics`** endete mit 500 (jsonb lehnt die Werte ab). Jetzt 400
  `Schemaverletzung`.
- Tests: `services/cpms/tests/test_api_json.py`.

## Änderungen 0.1.3 (2026-12-13)

- **CSIG: `basket_id` je System in `csig.yaml`.** `basket_id` = Gruppe (z. B. `RANDOM`), `name` = Ausprägung
  (z. B. `random60`, `random120`). CSIG sendet `basket_id` im `POST /v1/signals` mit; CPMS speichert das Feld
  wie bisher nur (API unverändert, Baskets deprecated). Ohne `basket_id` gilt `name`. Doppelte `name`-Werte
  lehnt CSIG beim Start ab, weil `name` die `signal_id` bildet.

## Änderungen 0.1.2 (2026-12-11, aus der Trade-Retro 10./11.12.)

- **Nachkauf begrenzt auf das Risikobudget je Asset.** Bisher bekam jeder Nachkauf ein frisches Budget
  (0,5 % × f_T der Equity), begrenzt nur durch 30 % Bestand und 2 % Gesamtrisiko. Dadurch lief z. B. BTC
  mit vier Nachkäufen auf rund 4 R Verlust. Jetzt teilen sich Erstkauf und Nachkäufe ein Budget: vom Budget
  wird das Risiko des vorhandenen Bestands bis zum (ggf. angehobenen) Stop abgezogen (Grenze `ASSET_RISK`,
  extern `RISK_BUDGET`). Liegt der Stop über dem Einstand, ist das Restrisiko 0 und Nachkauf wieder möglich.
- **Exit-Grund:** Ein Stop, der nur wegen stündlich neu berechnetem S minimal steigt, solange der Kurs nie
  über dem Einstand war, bleibt `INITIAL`. Ein Ausstieg dort heißt `STOP_LOSS`, nicht `TRAILING_STOP`.

## Änderungen 0.1.1 (2026-12-11)

Fehlerkorrektur Einheiten (Migration `services/cpms/migrations/002_risk_units.sql`, rechnet Altdaten um):

- `r_unit` ist jetzt das Risiko **je Stück** in USDC (E − Anfangsstop), wie in der CPOS-API beschrieben.
  Bisher stand dort das Gesamtrisiko der Position (Menge × (E − Stop), meist 10–25 USDC). Das Gesamtrisiko
  steht neu in `r_usdc` und ist die Basis für `net_r_multiple`; `unrealized_r` = (bid − E) / r_unit.
- `sigma_bar` ist jetzt die Volatilität **je 1-Minuten-Bar** (σ_eff / √60 = S / √720), dimensionslos.
  Bisher stand dort S (Bewegung über 12 h). S beim Einstieg steht neu in `s_entry`.
- Anfangsstop: zugeschlagener Dust (Einstand 0) senkte den Einstand E und damit den Stop. E wird jetzt nur
  aus der gekauften Menge berechnet.
- Rechenweg Stop/Größe (d_init, S = σ_h·√12) war korrekt; der Anfangsstop liegt immer zwischen 1,5 % und 8 %.
- Test `test_tax_outbox` hing an einem festen Datum und ist jetzt uhrunabhängig.

## Implementiert

| Bereich | Stand |
| --- | --- |
| `libs/common` | Konfiguration (`*_FILE`-Secrets), Decimal-Hilfen, UTC-Zeit, Symbole (BNB nie handelbar), Migrationsrunner mit Advisory-Lock, `QuoteReader` für die Kurs-DB, Test-Hilfen. |
| `services/postgres` | Init-Skript: Rollen und DBs `quotes`, `cpms`, `tax_ledger`, `cexe`, Passwörter aus Docker-Secrets. |
| `services/nginx` | Routing `/cpms/`, `/quotes/`, `/tax/api/`, `/tax/`; `/cpms/v1/signals` → 403; Rate-Limit für quotes. |
| `services/quotes_job` | Minütlicher Abruf `bookTicker` (bid/ask), Plausibilitätsprüfung, Lückenfüller aus 1m-Klines, Erst-Backfill (`backfill-gaps --initial-days 180`), View `price_hourly`, supercronic-Crontab. |
| `services/quotes_api` | `/prices`, `/currencies`, `/stats`, `/health` wie alte `quotes_openapi.yml`, Preis = Mid, `volume_24h` = 0, CORS. |
| `services/cexe` | API 1.1.0, Idempotenz, `DUPLICATE_CLIENT_ORDER_ID`, MOCK (Slippage 1–5 bps, Gebühr in BNB, Bestände in DB, Fehlerinjektion), LIVE gegen Binance REST (Signatur, exchangeInfo-Filter, myTrades für Börsenzeit, Rohantworten mit SHA-256). |
| `services/csig` | Rahmen (Intervalle, Instrumentenlisten, Timeout je System, Retry bei 5xx, deterministische `signal_id`), Systeme RANDOM und TREND (Trendfolge). |
| `services/cpms` | Komplette CPOS-API; Worker mit Risikoprüfung (Trend T, Vola S, Sizing, Gewichts- und Exposure-Grenzen, Cooldown, Drawdown/RISK_HALT, Bullenfallen-Gate), Trailing-Stops inkl. Break-even, Zeitstopp, RISK_OFF, Order-Lebenszyklus mit CEXE (Timeouts, Klärung per GET, Teilfills, Restverkauf, Dust), Abgleich gegen `/balances`, BNB-Hinweis, NAV-Snapshots, Postausgang an tax_ledger (nur LIVE). |
| `services/tax_ledger` | Ausführungen (idempotent, MOCK → 422), manuelle Bewegungen, FIFO je Asset/Konto, § 23 EStG Haltefrist (Europe/Berlin), EUR-Bewertung über EURUSDC, Freigrenze 1.000 €, Jahreszusammenfassung, Export-ZIP (CSV/JSON). Abnahmetests AT-01…18 aus den Anforderungen als Tests. |
| `services/tax_ledger_ui` | Einfache Web-Oberfläche für Bewegungen, manuelle Ausführungen, Bericht und Export. |
| `deploy/` | `network.sh`, `deploy.sh` (Tag, build, up -d), `backup.sh` (pg_dump + age), Apache-Vorlage. |

## Stubs und offene Punkte (TODO)

| Nr. | Wo | Was fehlt |
| --- | --- | --- |
| 1 | `services/quotes_job/src/quotes_job/recalibrate.py` | **Rekalibrierung alle 48 h per Backtest** ist nur ein Stub (Ablauf im Docstring beschrieben). Ändert keine Parameter. Tabelle `cpms.risk_params` und Rolle `cpms_recal` existieren schon. |
| 2 | `services/tax_ledger/.../service.py` `export_zip` | Kein `tax-report-YYYY.pdf`, keine Dateien `opening-tax-lots`, `reconciliation/*`, `evidence/*`. |
| 3 | `services/tax_ledger/.../engine.py` | Einkünfte nach § 22 Nr. 3 EStG (z. B. Staking) werden nicht berechnet, nur Warnung. |
| 4 | `services/cexe/src/cexe/binance.py` | **LIVE-Modus nie gegen die echte Börse getestet** (nur gegen gemockte HTTP-Antworten). Vor dem ersten Echtgeld-Lauf mit kleinem Betrag prüfen. |
| 5 | Kursabruf | Erledigt: Binance führt **EURUSDC** (geprüft 2026-12-31 über `exchangeInfo`). |
| 6 | `services/quotes_job/Dockerfile` | SHA-Prüfsumme für supercronic pinnen. |
| 7 | `services/nginx/nginx.conf` | IP-Allowlist für `/cpms/` ist ein Platzhalter (`203.0.113.10`). |
| 8 | `deploy/backup.sh` | Ziel außerhalb des Hosts und age-Schlüssel festlegen; kein eigener Backup-Container. |
| 9 | Alarme | Kanal offen (Fachkonzept, offene Frage 12). Alarme liegen nur in `cpms.alerts` und unter `GET /v1/alerts`. |
| 10 | CPMS-API | Unbekannte Felder im Request werden ignoriert (wie CPOS); prüfen, ob das gewünscht ist. |
| 11 | Fachkonzept, offene Fragen | Brutto/netto von `filled_base` bei Binance, Grundbestand im Konto, Parameterwerte (Startwerte aus dem Risikokonzept). |
| 12 | `services/csig/src/csig/systems/trend_system.py` | **TREND nicht kalibriert.** Startwerte geschätzt; Auswertungsskript (Nachspielen auf 180 Tagen Minutenkursen, Rendite nach 2/4/8 h, Treffer +0,5 % vor −1 S) fehlt noch. σ beim Nachrechnen nach Neustart je Stunde aus der DB, EMAs schwingen 60 h ein. |
| 12 | Anmeldung | Basic-Auth für `/tax/` und `/cpms/v1/control/` steht in `deploy/apache/cpms.conf`; htpasswd-Datei auf dem Host anlegen und Vorlage in den VirtualHost einbinden. |

## Nächste sinnvolle Schritte

1. Lokal oder auf dem Server: Netz, Postgres, quotes_job (Backfill), CEXE im MOCK, CPMS, CSIG starten und RANDOM gegen MOCK einige Tage laufen lassen.
2. Rekalibrierung (Stub 1) implementieren.
3. CEXE LIVE mit Kleinstbetrag gegen Binance prüfen (Stub 4, 5).
