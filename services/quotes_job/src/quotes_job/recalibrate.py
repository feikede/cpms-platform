"""Rekalibrierung alle 48 h per Backtest (Risikokonzept, Abschnitt Rekalibrierung).

STUB/TODO: Der Backtest selbst ist noch nicht implementiert. Vorgesehener Ablauf:
1. Signale der letzten 30 Tage aus cpms.signals laden (auch abgelehnte), Pruef-Fenster = juengste 7 Tage.
2. Auf den aelteren 23 Tagen ein Raster der erlaubten Parameter rechnen (k_init, k(g)-Skalierung,
   breakeven_at_g, time_stop_soft, Trendsperre, trap_overext_x). Ziel: Netto-Ergebnis - 0,5 * max. Rueckgang.
3. Median der besten 10 % waehlen (Plateau), auf dem Pruef-Fenster gegen die laufende Einstellung pruefen:
   nur uebernehmen, wenn >= 10 % besser und >= 60 Trades im Gesamtfenster.
4. Aenderungen je Lauf begrenzen und als neue Version in cpms.risk_params schreiben (Rolle cpms_recal).
Die Simulationsbausteine (Stops, Groesse, Gate) liegen in cpms.risk / cpms.stops und koennen
wiederverwendet werden, sobald cpms als Bibliothek in dieses Image installiert wird.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def run(cpms_db_url: str | None) -> int:
    log.warning("Rekalibrierung ist noch ein Stub (TODO), es werden keine Parameter geaendert")
    return 0
