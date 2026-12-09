# Betrieb

## Übersicht

```text
Internet ─443─> Apache2 (Host, TLS, Basic-Auth) ─> 127.0.0.1:8088 nginx (Container)
                                                     ├─ /cpms/     -> cpos-api:8098   (cpms-api)
                                                     ├─ /quotes/   -> quotes-api:8097
                                                     ├─ /tax/api/  -> tax-ledger:8000
                                                     └─ /tax/      -> tax-ledger-ui:8001
Docker-Netz cpms-net (extern):
  postgres (DBs quotes, cpms, tax_ledger, cexe; kein Host-Port)
  quotes-job (supercronic: fetch-quotes jede Minute, backfill-gaps stündlich, recalibrate alle 48 h)
  cexe:8099 (LIVE oder MOCK)   csig -> cpos-api:8098/v1/signals   cpms-worker (genau 1)
```

| Container | Compose-Datei | Port im Netz | DB-Rolle |
| --- | --- | --- | --- |
| postgres | `services/postgres/compose.yml` | 5432 | – |
| proxy (nginx) | `services/nginx/compose.yml` | Host 127.0.0.1:8088 | – |
| quotes-job | `services/quotes_job/compose.yml` | – | `quotes_writer`, `cpms_recal` |
| quotes-api | `services/quotes_api/compose.yml` | 8097 | `quotes_api` |
| cexe | `services/cexe/compose.yml` | 8099 | `cexe_app` |
| cpms-api (Alias `cpos-api`), cpms-worker | `services/cpms/compose.yml` | 8098 | `cpms_app` |
| csig | `services/csig/compose.yml` | – | `csig_app` (liest Kurse) |
| tax-ledger | `services/tax_ledger/compose.yml` | 8000 | `tax_ledger_app` |
| tax-ledger-ui | `services/tax_ledger_ui/compose.yml` | 8001 | – |

## Erstinstallation auf dem Server

1. Repository klonen, `./deploy/network.sh` (legt `cpms-net` an).
2. Secrets anlegen (nie ins Git), je eine Datei mit einem Passwort:
   `services/postgres/secrets/{pg_superuser_pw,quotes_writer_pw,cpms_app_pw,cpms_recal_pw,tax_ledger_app_pw,quotes_api_pw,csig_app_pw,cexe_app_pw}`, Rechte 600.
3. Je Service `*.env.example` nach `*.env` kopieren (z. B. `services/cpms/cpms.env`) und `CHANGE_ME` durch die Passwörter ersetzen. Binance-Schlüssel nur in `services/cexe/cexe.env` und nur für LIVE. API-Key bei Binance ohne Auszahlungsrecht, mit IP-Bindung.
4. Starten in dieser Reihenfolge: `make up SERVICE=postgres`, `quotes_job`, dann einmalig den Backfill
   `docker compose -f services/quotes_job/compose.yml exec quotes-job backfill-gaps --initial-days 180`,
   danach `quotes_api`, `cexe` (zuerst `CEXE_MODE=MOCK`), `tax_ledger`, `tax_ledger_ui`, `cpms`, `csig`, `nginx`.
5. Apache: `deploy/apache/cpms.conf` im VirtualHost einbinden, htpasswd anlegen, `apachectl configtest && systemctl reload apache2`.
6. Firewall: nur 22, 80, 443.

Migrationen laufen beim Start jedes Service automatisch (Advisory-Lock, nummerierte SQL-Dateien in `services/*/migrations/`).

## Deploy

`make deploy SERVICE=cpms TAG=v0.1.1` → Tag auschecken, Image bauen (alter Container läuft weiter), `compose up -d` ersetzt nur diesen Service.
Postgres und Kursabruf bleiben unberührt, daher entstehen beim CPMS-Deploy keine Kurslücken.
Der CPMS-Worker darf nie mehrfach laufen.

## Modus LIVE / MOCK

`CEXE_MODE` in `cexe.env`, Wechsel nur per Neustart. CPMS liest den Modus über `GET /config` von CEXE und merkt ihn sich (`kv.cexe_mode`).
**MOCK-Fills gehen nie an tax_ledger** (keine Einstellung dafür). Vor dem Wechsel auf LIVE: CPMS-Datenbank für den Echtbetrieb neu aufsetzen oder Testpositionen schließen, MOCK-Bestände sind nicht real.

## Überwachung

- `GET /cpms/v1/health`, `/v1/ready`, `/v1/alerts`, `/v1/metrics` (Prometheus-Text, Namen `cpos_*` aus der alten API).
- Wichtige Alerts: `BNB_LOW` (BNB nachkaufen und in der tax_ledger-UI buchen), `PRODUCT_LOCKED` (Abweichung beim Abgleich, Produkt für Käufe gesperrt), `RECONCILE_FAILED` (z. B. CEXE nicht erreichbar), `RISK_OFF`, `PRICE_STALE`/`FEED_DEAD`, `EXIT_NOT_POSSIBLE`, `OUTBOX_STUCK`, `TAX_LEDGER_REJECTED`, `WORKER_EXCEPTION`.
- Kurs-Abruf: Tabelle `quotes.fetch_log`; `GET /quotes/stats`.

## Steuer

Manuelle Buchungen (Einzahlungen, Auszahlungen, BNB-Käufe) in der UI unter `/tax/`. Jahresbericht: `/tax/api/v1/reports/{jahr}/summary`, Export `/export`.

## Backup

`deploy/backup.sh` (pg_dump aller DBs, mit age verschlüsselt). Ziel außerhalb des Hosts ist noch offen (siehe `docs/status.md`).
