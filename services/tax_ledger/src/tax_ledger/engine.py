"""Deterministische Steuer-Engine: FIFO-Lots je Asset und Konto, Veraeusserungen nach § 23 EStG.

Gleiche Eingaben + gleiche Regelversion => identisches Ergebnis (NFR-03, AT-18).
Gewinn G = V - A - K (Erloes - Anschaffungskosten inkl. Nebenkosten - Veraeusserungskosten).
Haltefrist kalenderbasiert in deutscher Ortszeit: steuerpflichtig, wenn Veraeusserungsdatum <= Anschaffungsdatum
+ 1 Jahr (Fristende nach § 188 BGB am gleichnamigen Tag; Verkauf am Jahrestag ist noch innerhalb der Frist).
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

CALC_VERSION = "DE_PRIVATE_EStG23/1.0.0"
REGIME = "DE_PRIVATE_EStG23"
BERLIN = ZoneInfo("Europe/Berlin")
FIAT = frozenset({"EUR"})
ZERO = Decimal(0)

ACQUIRE_TYPES = {"CRYPTO_DEPOSIT", "STAKING_REWARD", "INTEREST", "REBATE"}
MANUAL_TYPES = ACQUIRE_TYPES | {"CRYPTO_WITHDRAWAL", "INTERNAL_TRANSFER", "NETWORK_FEE", "ADJUSTMENT",
                                "FIAT_DEPOSIT", "FIAT_WITHDRAWAL"}


@dataclass(frozen=True)
class Execution:
    id: str
    trade_id: str
    executed_at: datetime
    account_id: str
    side: str
    base_asset: str
    quote_asset: str
    base_quantity: Decimal
    quote_quantity: Decimal
    fee_asset: str | None
    fee_quantity: Decimal
    gross_value_eur: Decimal | None
    fee_value_eur: Decimal | None


@dataclass(frozen=True)
class Movement:
    id: str
    movement_type: str
    asset: str
    quantity: Decimal
    occurred_at: datetime
    account_id: str
    destination: str | None = None
    value_eur: Decimal | None = None
    acquired_at: datetime | None = None


@dataclass
class Lot:
    lot_id: str
    asset: str
    account_id: str
    acquired_at: datetime
    acquisition_id: str
    original_quantity: Decimal
    remaining_quantity: Decimal
    acquisition_cost_eur: Decimal
    acquisition_fee_eur: Decimal
    remaining_cost_eur: Decimal
    cost_missing: bool = False

    @property
    def unit_cost_eur(self) -> Decimal:
        return self.acquisition_cost_eur / self.original_quantity if self.original_quantity else ZERO


@dataclass
class Disposal:
    disposal_id: str
    trade_id: str
    lot_id: str | None
    asset: str
    account_id: str
    quantity: Decimal
    acquired_at: datetime | None
    disposed_at: datetime
    holding_period_days: int | None
    acquisition_cost_eur: Decimal
    proceeds_eur: Decimal
    disposal_fee_eur: Decimal
    realized_pnl_eur: Decimal
    tax_relevant: bool
    tax_regime: str
    tax_year: int
    calculation_version: str
    kind: str
    warning: str | None = None


@dataclass
class Result:
    lots: list[Lot] = field(default_factory=list)
    disposals: list[Disposal] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def digest(self) -> str:
        def norm(o):
            d = asdict(o)
            return {k: (str(v) if isinstance(v, (Decimal, datetime)) else v) for k, v in d.items()}
        blob = json.dumps({"lots": [norm(x) for x in self.lots], "disposals": [norm(x) for x in self.disposals]},
                          sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()


def local_date(ts: datetime) -> date:
    return ts.astimezone(BERLIN).date()


def add_one_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:          # 29. Februar -> 28. Februar
        return d.replace(year=d.year + 1, day=28)


def is_within_holding_period(acquired_at: datetime, disposed_at: datetime) -> bool:
    return local_date(disposed_at) <= add_one_year(local_date(acquired_at))


class Book:
    def __init__(self) -> None:
        self.lots: dict[tuple[str, str], deque[Lot]] = defaultdict(deque)
        self.all_lots: list[Lot] = []
        self.disposals: list[Disposal] = []
        self.warnings: list[str] = []
        self.seq = 0

    def acquire(self, asset: str, account: str, qty: Decimal, cost: Decimal | None, at: datetime, acq_id: str,
                fee_eur: Decimal = ZERO) -> None:
        if asset in FIAT or qty <= 0:
            return
        missing = cost is None
        if missing:
            self.warnings.append(f"Anschaffungskosten fehlen: {asset} {qty} ({acq_id})")
            cost = ZERO
        lot = Lot(f"{acq_id}:{asset}:{len(self.all_lots)}", asset, account, at, acq_id, qty, qty, cost, fee_eur, cost,
                  missing)
        self.lots[(asset, account)].append(lot)
        self.all_lots.append(lot)

    def take(self, asset: str, account: str, qty: Decimal, ref: str) -> list[tuple[Lot | None, Decimal, Decimal]]:
        """Entnimmt FIFO; liefert (Lot, Menge, anteilige Kosten). Fehlbestand -> (None, Rest, 0) + Warnung."""
        out = []
        dq = self.lots[(asset, account)]
        rest = qty
        while rest > 0 and dq:
            lot = dq[0]
            take = min(rest, lot.remaining_quantity)
            cost = lot.remaining_cost_eur * take / lot.remaining_quantity
            lot.remaining_quantity -= take
            lot.remaining_cost_eur -= cost
            out.append((lot, take, cost))
            rest -= take
            if lot.remaining_quantity <= 0:
                dq.popleft()
        if rest > 0:
            self.warnings.append(f"Negativer rechnerischer Bestand: {asset} fehlt {rest} bei {ref} (NFR-07)")
            out.append((None, rest, ZERO))
        return out

    def dispose(self, asset: str, account: str, qty: Decimal, proceeds: Decimal | None, fee_eur: Decimal,
                at: datetime, ref: str, kind: str) -> None:
        if asset in FIAT or qty <= 0:
            return
        warn = None
        if proceeds is None:
            warn = "EUR-Bewertung fehlt"
            self.warnings.append(f"EUR-Bewertung fehlt: {ref} ({asset})")
            proceeds = ZERO
        for lot, q, cost in self.take(asset, account, qty, ref):
            share = q / qty
            p, f = proceeds * share, fee_eur * share
            acq = lot.acquired_at if lot else None
            relevant = is_within_holding_period(acq, at) if acq else True
            w = warn or ("Anschaffungskosten fehlen" if lot is None or lot.cost_missing else None)
            self.seq += 1
            self.disposals.append(Disposal(
                f"{ref}:{asset}:{self.seq}", ref, lot.lot_id if lot else None, asset, account, q, acq, at,
                (local_date(at) - local_date(acq)).days if acq else None, cost, p, f, p - cost - f, relevant, REGIME,
                local_date(at).year, CALC_VERSION, kind, w))

    def move(self, asset: str, src: str, dst: str, qty: Decimal, ref: str) -> None:
        for lot, q, cost in self.take(asset, src, qty, ref):
            if lot is None:
                continue
            nl = Lot(f"{lot.lot_id}>{dst}", asset, dst, lot.acquired_at, lot.acquisition_id, q, q, cost, ZERO, cost,
                     lot.cost_missing)
            self.lots[(asset, dst)].append(nl)
            self.all_lots.append(nl)
        # FIFO-Reihenfolge im Zielkonto nach Anschaffungszeitpunkt herstellen
        self.lots[(asset, dst)] = deque(sorted(self.lots[(asset, dst)], key=lambda x: (x.acquired_at, x.lot_id)))


def _apply_execution(b: Book, e: Execution) -> None:
    gross, fee_eur = e.gross_value_eur, e.fee_value_eur or ZERO
    ref = e.trade_id
    fee_other = e.fee_asset not in (None, e.base_asset, e.quote_asset)
    if e.fee_quantity > 0 and e.fee_value_eur is None:
        b.warnings.append(f"EUR-Wert der Gebuehr fehlt: {ref}")
    if e.side == "BUY":
        base_net = e.base_quantity - (e.fee_quantity if e.fee_asset == e.base_asset else ZERO)
        # Gebuehr in Fremdwaehrung (z. B. BNB) oder im Quote-Asset: eigene Veraeusserung (Abschnitt 8)
        if fee_other or (e.fee_asset == e.quote_asset and e.fee_quantity > 0):
            b.dispose(e.fee_asset, e.account_id, e.fee_quantity, e.fee_value_eur, ZERO, e.executed_at, ref, "FEE")
        b.dispose(e.quote_asset, e.account_id, e.quote_quantity, gross, ZERO, e.executed_at, ref, "TRADE")
        cost = None if gross is None else gross + (ZERO if e.fee_asset == e.base_asset else fee_eur)
        b.acquire(e.base_asset, e.account_id, base_net, cost, e.executed_at, ref, fee_eur)
    else:
        if fee_other or (e.fee_asset == e.base_asset and e.fee_quantity > 0):
            b.dispose(e.fee_asset, e.account_id, e.fee_quantity, e.fee_value_eur, ZERO, e.executed_at, ref, "FEE")
        b.dispose(e.base_asset, e.account_id, e.base_quantity, gross, fee_eur, e.executed_at, ref, "TRADE")
        quote_net = e.quote_quantity - (e.fee_quantity if e.fee_asset == e.quote_asset else ZERO)
        q_cost = None if gross is None else gross - (fee_eur if e.fee_asset == e.quote_asset else ZERO)
        b.acquire(e.quote_asset, e.account_id, quote_net, q_cost, e.executed_at, ref)


def _apply_movement(b: Book, m: Movement) -> None:
    t = m.movement_type
    if t in ("FIAT_DEPOSIT", "FIAT_WITHDRAWAL"):
        return
    if t in ACQUIRE_TYPES or (t == "ADJUSTMENT" and m.quantity > 0):
        b.acquire(m.asset, m.account_id, abs(m.quantity), m.value_eur, m.acquired_at or m.occurred_at, m.id)
        if t in ("STAKING_REWARD", "INTEREST"):
            b.warnings.append(f"{t} {m.asset}: Einkuenfte nach § 22 Nr. 3 EStG werden nicht berechnet (TODO)")
    elif t == "INTERNAL_TRANSFER":
        if not m.destination:
            b.warnings.append(f"INTERNAL_TRANSFER ohne Zielkonto: {m.id}")
            return
        b.move(m.asset, m.account_id, m.destination, abs(m.quantity), m.id)
    elif t == "NETWORK_FEE":
        b.dispose(m.asset, m.account_id, abs(m.quantity), m.value_eur, ZERO, m.occurred_at, m.id, "NETWORK_FEE")
    elif t in ("CRYPTO_WITHDRAWAL",) or (t == "ADJUSTMENT" and m.quantity < 0):
        b.take(m.asset, m.account_id, abs(m.quantity), m.id)
        b.warnings.append(f"{t} {m.asset} {m.quantity}: als Abgang ohne Erloes gebucht - Auszahlung an fremde "
                          "Adressen waere eine Veraeusserung, bitte pruefen")


def compute(executions: list[Execution], movements: list[Movement], cutoff: datetime | None = None) -> Result:
    events: list[tuple[datetime, int, str, object]] = []
    for m in movements:
        events.append((m.occurred_at, 0, m.id, m))
    for e in executions:
        events.append((e.executed_at, 1, e.id, e))
    events.sort(key=lambda x: (x[0], x[1], x[2]))
    b = Book()
    for ts, kind, _id, ev in events:
        if cutoff is not None and ts > cutoff:
            break
        if kind == 0:
            _apply_movement(b, ev)
        else:
            _apply_execution(b, ev)
    return Result(b.all_lots, b.disposals, b.warnings)


def balances_from(result: Result) -> dict[tuple[str, str], Decimal]:
    out: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for lot in result.lots:
        out[(lot.asset, lot.account_id)] += lot.remaining_quantity
    return dict(out)
