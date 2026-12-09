"""Konfiguration aus Umgebungsvariablen.

Jede Variable NAME kann alternativ als NAME_FILE gesetzt werden; dann wird der
Inhalt der Datei gelesen (Docker-Secrets). Geheimnisse nie loggen.
"""
from __future__ import annotations

import os
from decimal import Decimal


def env(name: str, default: str | None = None, *, required: bool = False) -> str | None:
    file_var = os.environ.get(f"{name}_FILE")
    if file_var:
        with open(file_var, encoding="utf-8") as fh:
            return fh.read().strip()
    val = os.environ.get(name)
    if val is None or val == "":
        if required:
            raise RuntimeError(f"Umgebungsvariable {name} fehlt")
        return default
    return val


def env_int(name: str, default: int) -> int:
    v = env(name)
    return int(v) if v is not None else default


def env_float(name: str, default: float) -> float:
    v = env(name)
    return float(v) if v is not None else default


def env_decimal(name: str, default: str) -> Decimal:
    return Decimal(env(name, default))


def env_bool(name: str, default: bool) -> bool:
    v = env(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on", "ja"}


def env_list(name: str, default: str = "") -> list[str]:
    v = env(name, default) or ""
    return [x.strip() for x in v.split(",") if x.strip()]
