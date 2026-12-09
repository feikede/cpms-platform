"""Einheitliches Logging (eine Zeile je Ereignis, UTC)."""
from __future__ import annotations

import logging
import os
import time


def setup_logging(service: str) -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    fmt = f"%(asctime)sZ {service} %(levelname)s %(name)s: %(message)s"
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=level, format=fmt, datefmt="%Y-%m-%dT%H:%M:%S")
