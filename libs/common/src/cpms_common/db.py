"""Datenbankzugriff (SQLAlchemy Core, psycopg 3)."""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def normalize_url(url: str) -> str:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(url: str, *, pool_size: int = 5) -> Engine:
    return create_engine(normalize_url(url), pool_size=pool_size, max_overflow=5, pool_pre_ping=True,
                         future=True)
