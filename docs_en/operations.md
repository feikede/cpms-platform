# Operations

> English translation of [`docs/betrieb.md`](../docs/betrieb.md). The German original is authoritative.

## Overview

```text
Internet ─443─> Apache2 (host, TLS, Basic Auth) ─> 127.0.0.1:8088 nginx (container)
                                                     ├─ /cpms/     -> cpos-api:8098   (cpms-api)
                                                     ├─ /quotes/   -> quotes-api:8097
                                                     ├─ /tax/api/  -> tax-ledger:8000
                                                     └─ /tax/      -> tax-ledger-ui:8001
Docker network cpms-net (external):
  postgres (DBs quotes, cpms, tax_ledger, cexe; no host port)
  quotes-job (supercronic: fetch-quotes every minute, backfill-gaps hourly, recalibrate every 48 h)
  cexe:8099 (LIVE or MOCK)   csig -> cpos-api:8098/v1/signals   cpms-worker (exactly 1)
```

| Container | Compose file | Port in network | DB role |
| --- | --- | --- | --- |
| postgres | `services/postgres/compose.yml` | 5432 | – |
| proxy (nginx) | `services/nginx/compose.yml` | Host 127.0.0.1:8088 | – |
| quotes-job | `services/quotes_job/compose.yml` | – | `quotes_writer`, `cpms_recal` |
| quotes-api | `services/quotes_api/compose.yml` | 8097 | `quotes_api` |
| cexe | `services/cexe/compose.yml` | 8099 | `cexe_app` |
| cpms-api (alias `cpos-api`), cpms-worker | `services/cpms/compose.yml` | 8098 | `cpms_app` |
| csig | `services/csig/compose.yml` | – | `csig_app` (reads quotes) |
| tax-ledger | `services/tax_ledger/compose.yml` | 8000 | `tax_ledger_app` |
| tax-ledger-ui | `services/tax_ledger_ui/compose.yml` | 8001 | – |

## Initial installation on the server

1. Clone the repository, run `./deploy/network.sh` (creates `cpms-net`).
2. Create secrets (never in Git), one file per password:
   `services/postgres/secrets/{pg_superuser_pw,quotes_writer_pw,cpms_app_pw,cpms_recal_pw,tax_ledger_app_pw,quotes_api_pw,csig_app_pw,cexe_app_pw}`, permissions 600.
3. For each service, copy `*.env.example` to `*.env` (e.g. `services/cpms/cpms.env`) and replace `CHANGE_ME` with the passwords. Binance keys only in `services/cexe/cexe.env` and only for LIVE. Binance API key without withdrawal permission, with IP restriction.
4. Start in this order: `make up SERVICE=postgres`, `quotes_job`, then run the backfill once
   `docker compose -f services/quotes_job/compose.yml exec quotes-job backfill-gaps --initial-days 180`,
   then `quotes_api`, `cexe` (first with `CEXE_MODE=MOCK`), `tax_ledger`, `tax_ledger_ui`, `cpms`, `csig`, `nginx`.
5. Apache: include `deploy/apache/cpms.conf` in the VirtualHost, create htpasswd, `apachectl configtest && systemctl reload apache2`.
6. Firewall: only 22, 80, 443.

Migrations run automatically when each service starts (advisory lock, numbered SQL files in `services/*/migrations/`).

## Deploy

`make deploy SERVICE=cpms TAG=v0.1.1` → check out the tag, build the image (old container keeps running), `compose up -d` replaces only this service.
Postgres and quote fetching are not touched, so a CPMS deploy causes no gaps in the quote data.
The CPMS worker must never run more than once.

## LIVE / MOCK mode

`CEXE_MODE` in `cexe.env`, changed only by restart. CPMS reads the mode via `GET /config` from CEXE and stores it (`kv.cexe_mode`).
**MOCK fills never go to tax_ledger** (there is no setting for it). Before switching to LIVE: set up the CPMS database fresh for live operation or close test positions; MOCK holdings are not real.

## Monitoring

- `GET /cpms/v1/health`, `/v1/ready`, `/v1/alerts`, `/v1/metrics` (Prometheus text, names `cpos_*` from the old API).
- Important alerts: `BNB_LOW` (buy BNB and book it in the tax_ledger UI), `PRODUCT_LOCKED` (mismatch during reconciliation, product blocked for buys), `RECONCILE_FAILED` (e.g. CEXE unreachable), `RISK_OFF`, `PRICE_STALE`/`FEED_DEAD`, `EXIT_NOT_POSSIBLE`, `OUTBOX_STUCK`, `TAX_LEDGER_REJECTED`, `WORKER_EXCEPTION`.
- Quote fetching: table `quotes.fetch_log`; `GET /quotes/stats`.

## Tax

Manual bookings (deposits, withdrawals, BNB purchases) in the UI under `/tax/`. Annual report: `/tax/api/v1/reports/{year}/summary`, export `/export`.

## Backup

`deploy/backup.sh` (pg_dump of all DBs, encrypted with age). The off-host target is still open (see [status.md](status.md)).
