"""Gemeinsame pytest-Fixtures fuer das Monorepo.

Datenbanktests brauchen eine PostgreSQL-Instanz. Die URL kommt aus
TEST_PG_URL (Default: postgresql+psycopg://postgres@localhost:5432/postgres).
Jede Test-Session legt frische Datenbanken mit Zufallssuffix an und loescht sie danach.
Ist kein PostgreSQL erreichbar, werden die DB-Tests uebersprungen.
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

PG_URL = os.environ.get("TEST_PG_URL", "postgresql+psycopg://postgres@localhost:5432/postgres")


def _admin_engine():
    return create_engine(PG_URL, isolation_level="AUTOCOMMIT", pool_pre_ping=True)


@pytest.fixture(scope="session")
def pg_available() -> bool:
    try:
        with _admin_engine().connect() as c:
            c.execute(text("select 1"))
        return True
    except Exception:
        return False


@pytest.fixture
def make_db(pg_available):
    """Fabrik: make_db('cpms') -> URL einer frischen, leeren Datenbank."""
    if not pg_available:
        pytest.skip("PostgreSQL nicht erreichbar (TEST_PG_URL)")
    created: list[str] = []
    admin = _admin_engine()

    def _make(prefix: str) -> str:
        name = f"t_{prefix}_{uuid.uuid4().hex[:8]}"
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        created.append(name)
        return make_url(PG_URL).set(database=name).render_as_string(hide_password=False)

    yield _make
    with admin.connect() as c:
        for name in created:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
