"""Minimaler Migrationsrunner: wendet nummerierte SQL-Dateien eines Ordners an.

Jede Datei NNN_name.sql laeuft genau einmal in einer Transaktion. Der Stand steht in
schema_migrations. Ein Advisory-Lock verhindert, dass zwei Prozesse gleichzeitig migrieren.
Migrationen laufen beim Start des jeweiligen Service.
"""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)
LOCK_ID = 7_201_337


def apply_migrations(engine: Engine, directory: str | Path) -> list[str]:
    directory = Path(directory)
    files = sorted(p for p in directory.glob("*.sql"))
    applied: list[str] = []
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"))
        done = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
        for f in files:
            if f.name in done:
                continue
            log.info("Migration %s", f.name)
            # direkt ueber den DB-API-Cursor ohne Parameter, damit '%' im SQL kein Platzhalter ist
            with conn.connection.dbapi_connection.cursor() as cur:
                cur.execute(f.read_text(encoding="utf-8"))
            conn.execute(text("INSERT INTO schema_migrations(version) VALUES (:v)"), {"v": f.name})
            applied.append(f.name)
    return applied


def find_migrations_dir(package_file: str, env_value: str | None = None) -> Path:
    """Sucht den migrations/-Ordner: Env-Variable, Quellbaum (services/X/migrations) oder /app/migrations."""
    candidates = []
    if env_value:
        candidates.append(Path(env_value))
    here = Path(package_file).resolve()
    for parent in list(here.parents)[:4]:   # .../services/X/src/pkg/file.py -> services/X/migrations
        candidates.append(parent / "migrations")
    candidates.append(Path("/app/migrations"))
    for c in candidates:
        if c.is_dir():
            return c
    raise FileNotFoundError("migrations/ nicht gefunden")
