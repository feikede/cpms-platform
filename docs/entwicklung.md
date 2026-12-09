# Entwicklung

## PyCharm einrichten

1. Ordner `cpms-platform` als Projekt öffnen, `git init` falls noch kein Repository.
2. Interpreter: ein gemeinsames venv mit Python 3.12 im Projekt (`.venv`) reicht für die Entwicklung:
   ```bash
   python3.12 -m venv .venv && . .venv/bin/activate
   pip install -e libs/common -e services/quotes_job -e services/quotes_api -e services/cexe \
               -e services/csig -e services/cpms -e services/tax_ledger -e services/tax_ledger_ui
   pip install pytest pyyaml
   ```
   Alternativ ohne Installation: `src`-Ordner aller Services und `libs/common/src` als *Sources Root* markieren;
   `pyproject.toml` im Root setzt für pytest den `pythonpath` bereits auf alle `src`-Ordner.
3. Run Configuration für Tests: pytest, Working directory = Repo-Root.

## Lokales PostgreSQL für Tests

Die DB-Tests legen je Test eine frische Datenbank an und löschen sie wieder. Verbindung über `TEST_PG_URL`
(Standard `postgresql+psycopg://postgres@localhost:5432/postgres`). Schnellster Weg:

```bash
docker run -d --name cpms-test-pg -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18
```

Ohne erreichbares PostgreSQL werden DB-Tests übersprungen, nicht als Fehler gewertet.

## Tests

```bash
python -m pytest                       # alles (inkl. e2e RANDOM gegen MOCK, ca. 1-2 min)
python -m pytest -m "not db and not e2e"   # reine Logik, ohne DB
python -m pytest services/cpms         # ein Service
python -m pytest tests/e2e -s          # Gesamttest mit Ausgabe
```

Marker: `db` (braucht PostgreSQL), `e2e` (Gesamttest).

## Konventionen

- Geldbeträge und Mengen immer `Decimal` (Hilfen in `cpms_common.decimals`), nie `float`. In JSON als String.
- Zeiten immer UTC, ISO 8601 mit `Z` (`cpms_common.timeutil.iso`). Nur tax_ledger rechnet Fristen in Europe/Berlin.
- SQLAlchemy Core 2 mit `text()`-SQL und psycopg 3, kein ORM. Schema nur über nummerierte Dateien in `services/<svc>/migrations/NNN_name.sql`; bestehende Migrationen nie ändern, immer eine neue anlegen.
- Jeder Service: `src/<paket>/`, `tests/`, `Dockerfile` (Build-Kontext = Repo-Root, kopiert `libs/common` mit), `compose.yml` (Netz `cpms-net` extern), `<svc>.env.example`.
- Keine Secrets im Repo. Nur `*.env.example` mit `CHANGE_ME`.
- Symbole: intern Basis-Asset (`ETH`), CEXE-Produkt `ETH-USDC`, Binance `ETHUSDC` (`cpms_common.symbols`).
- Idempotenz: `client_order_id` ist deterministisch (UUIDv5), Fills werden über `fill_id` genau einmal gebucht, tax_ledger dedupliziert über `exchange` + `trade_id`.
- Code-Kommentare und Doku auf Deutsch, Bezeichner englisch.

## Specs neu erzeugen

`specs/tax_ledger_openapi.yml` ist aus dem Code generiert:

```bash
python -c "import yaml;from sqlalchemy import create_engine;from tax_ledger.api import create_app;\
a=create_app(engine=create_engine('postgresql+psycopg://x@localhost/x'),migrate=False);\
yaml.safe_dump(a.openapi(),open('specs/tax_ledger_openapi.yml','w'),allow_unicode=True,sort_keys=False)"
```
