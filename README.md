# cpms-platform

Monorepo für **CPMS** (Crypto Position Management System) und seine Dienste: Kursabruf und Kurs-API, Execution-Service CEXE
(Binance, LIVE/MOCK), Signalrahmen CSIG, Steuer-Service tax_ledger mit UI. Python 3.12, FastAPI, PostgreSQL, Docker Compose.

- Einstieg für Entwickler und Claude: [CLAUDE.md](CLAUDE.md)
- Entscheidungen: [docs/decisions.md](docs/decisions.md) · Stand und Stubs: [docs/status.md](docs/status.md)
- Konzepte: [docs/fachkonzept.md](docs/fachkonzept.md), [docs/risikokonzept.md](docs/risikokonzept.md)
- Betrieb: [docs/betrieb.md](docs/betrieb.md) · Entwicklung und Tests: [docs/entwicklung.md](docs/entwicklung.md)
- English documentation: [docs_en/](docs_en/README.md) (Übersetzung, maßgeblich bleibt `docs/`)

```bash
python -m pytest                  # alle Tests (PostgreSQL lokal)
make deploy SERVICE=cpms TAG=v0.1.0
```
![The cpms trader dashboard](./docs/cpms-trader-dashboard.png)