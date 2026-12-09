"""Speicherung (append-only), Neuberechnung und Berichte."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from cpms_common.decimals import fmt, round_to
from cpms_common.timeutil import iso

from . import engine as eng
from .valuation import Valuation, Valuer

FREIGRENZE_EUR = Decimal(1000)


class Rejected(Exception):
    def __init__(self, status: int, code: str, msg: str):
        super().__init__(msg)
        self.status, self.code, self.msg = status, code, msg


def _raw(c: Connection, source: str, payload: dict) -> str:
    blob = json.dumps(payload, sort_keys=True, default=str)
    rid = str(uuid.uuid4())
    c.execute(text("INSERT INTO raw_payloads(id, source, payload, sha256) VALUES (:i,:s,:p,:h)"),
              {"i": rid, "s": source, "p": blob, "h": hashlib.sha256(blob.encode()).hexdigest()})
    return rid


def _store_valuation(c: Connection, v: Valuation) -> str:
    vid = str(uuid.uuid4())
    c.execute(text("INSERT INTO market_valuations(id, asset, valuation_timestamp, price_eur, price_source, "
                   "conversion_path, valuation_method, source_timestamp, raw_rate) VALUES (:i,:a,:t,:p,:s,:cp,:m,:st,:r)"),
              {"i": vid, "a": v.asset, "t": v.valuation_timestamp, "p": v.price_eur, "s": v.price_source,
               "cp": v.conversion_path, "m": v.valuation_method, "st": v.source_timestamp, "r": v.raw_rate})
    return vid


class Ledger:
    def __init__(self, engine: Engine, valuer: Valuer):
        self.engine = engine
        self.valuer = valuer

    # --- Eingang ---------------------------------------------------------------------------
    def add_execution(self, data: dict, source: str = "CPMS") -> tuple[int, dict]:
        trade_id = str(data["trade_id"])
        if trade_id.startswith("MOCK-") or str(data.get("exchange_trade_id", "")).startswith("MOCK-"):
            # Feste Regel (Rainer 2026-12-09): MOCK-Fills duerfen nie in das Steuer-Ledger
            raise Rejected(422, "MOCK_FILL_REJECTED", "MOCK-Fills werden nie angenommen")
        with self.engine.begin() as c:
            ex = c.execute(text("SELECT id FROM trade_executions WHERE exchange=:e AND trade_id=:t"),
                           {"e": data["exchange"], "t": trade_id}).first()
            if ex:
                return 200, {"id": str(ex.id), "status": "DUPLICATE"}          # idempotent (AT-14, NFR-06)
            raw_id = _raw(c, source, data)
            at = data["executed_at"]
            base_q, quote_q = Decimal(data["base_quantity"]), Decimal(data["quote_quantity"])
            fee_q = Decimal(data.get("fee_quantity") or "0")
            fee_asset = data.get("fee_asset")
            v = self.valuer.price_eur(data["quote_asset"], at)
            gross = round_to(quote_q * v.price_eur, 8) if v.price_eur is not None else None
            if data.get("gross_value_eur") is not None and source == "MANUAL":
                gross = Decimal(data["gross_value_eur"])
                v = Valuation(data["quote_asset"], at, gross / quote_q if quote_q else None, "MANUAL", "manuell",
                              "MANUAL", at, None)
            vid = _store_valuation(c, v)
            fee_eur, fvid = Decimal(0), None
            if fee_q > 0 and fee_asset:
                if data.get("fee_value_eur") is not None and source == "MANUAL":
                    fee_eur = Decimal(data["fee_value_eur"])
                else:
                    fv = self.valuer.price_eur(fee_asset, at)
                    if fv.price_eur is None and fee_asset == data["base_asset"] and v.price_eur is not None:
                        fv = Valuation(fee_asset, at, Decimal(data["execution_price"]) * v.price_eur, "execution",
                                       f"{fee_asset} zum Ausfuehrungskurs", "POINT_IN_TIME", at, None)
                    fvid = _store_valuation(c, fv)
                    fee_eur = round_to(fee_q * fv.price_eur, 8) if fv.price_eur is not None else None
            tid = str(uuid.uuid4())
            c.execute(text(
                "INSERT INTO trade_executions(id, exchange, account_id, trade_id, order_id, client_order_id, executed_at, "
                "ts_source, symbol, side, base_asset, quote_asset, base_quantity, quote_quantity, execution_price, "
                "fee_asset, fee_quantity, gross_value_eur, fee_value_eur, valuation_id, fee_valuation_id, raw_payload_id, "
                "source) VALUES (:id,:ex,:acc,:tid,:oid,:coid,:at,:tss,:sym,:side,:b,:q,:bq,:qq,:px,:fa,:fq,:g,:fe,:vid,"
                ":fvid,:raw,:src)"),
                {"id": tid, "ex": data["exchange"], "acc": data["account_id"], "tid": trade_id,
                 "oid": data.get("order_id"), "coid": data.get("client_order_id"), "at": at,
                 "tss": data.get("ts_source"), "sym": data["symbol"], "side": data["side"], "b": data["base_asset"],
                 "q": data["quote_asset"], "bq": base_q, "qq": quote_q, "px": Decimal(data["execution_price"]),
                 "fa": fee_asset, "fq": fee_q, "g": gross, "fe": fee_eur, "vid": vid, "fvid": fvid, "raw": raw_id,
                 "src": source})
        warn = [] if gross is not None else ["EUR-Bewertung fehlt (NFR-13)"]
        return 201, {"id": tid, "status": "CREATED", "gross_value_eur": fmt(gross), "warnings": warn}

    def add_movement(self, data: dict) -> dict:
        if data["movement_type"] not in eng.MANUAL_TYPES:
            raise Rejected(400, "INVALID_TYPE", f"movement_type muss eines von {sorted(eng.MANUAL_TYPES)} sein")
        with self.engine.begin() as c:
            raw_id = _raw(c, "MANUAL", data)
            mid = str(uuid.uuid4())
            c.execute(text(
                "INSERT INTO asset_movements(id, movement_type, asset, quantity, occurred_at, account_id, origin, "
                "destination, reference, tx_hash, network, value_eur, acquired_at, note, raw_payload_id) VALUES "
                "(:id,:t,:a,:q,:o,:acc,:orig,:dst,:ref,:tx,:net,:v,:aq,:n,:raw)"),
                {"id": mid, "t": data["movement_type"], "a": data["asset"].upper(), "q": Decimal(data["quantity"]),
                 "o": data["occurred_at"], "acc": data["account_id"], "orig": data.get("origin"),
                 "dst": data.get("destination"), "ref": data.get("reference"), "tx": data.get("tx_hash"),
                 "net": data.get("network"),
                 "v": Decimal(data["value_eur"]) if data.get("value_eur") is not None else None,
                 "aq": data.get("acquired_at"), "n": data.get("note"), "raw": raw_id})
        return {"id": mid, "status": "CREATED"}

    # --- Berechnung --------------------------------------------------------------------------
    def load_inputs(self, c: Connection) -> tuple[list[eng.Execution], list[eng.Movement]]:
        ex = [eng.Execution(str(r.id), r.trade_id, r.executed_at, r.account_id, r.side, r.base_asset, r.quote_asset,
                            Decimal(r.base_quantity), Decimal(r.quote_quantity), r.fee_asset, Decimal(r.fee_quantity),
                            Decimal(r.gross_value_eur) if r.gross_value_eur is not None else None,
                            Decimal(r.fee_value_eur) if r.fee_value_eur is not None else None)
              for r in c.execute(text("SELECT * FROM trade_executions ORDER BY executed_at, id"))]
        mv = [eng.Movement(str(r.id), r.movement_type, r.asset, Decimal(r.quantity), r.occurred_at, r.account_id,
                           r.destination, Decimal(r.value_eur) if r.value_eur is not None else None, r.acquired_at)
              for r in c.execute(text("SELECT * FROM asset_movements ORDER BY occurred_at, id"))]
        return ex, mv

    def recalculate(self) -> dict:
        with self.engine.begin() as c:
            ex, mv = self.load_inputs(c)
            res = eng.compute(ex, mv)
            c.execute(text("DELETE FROM tax_disposals"))
            c.execute(text("DELETE FROM tax_lots"))
            for lot in res.lots:
                c.execute(text("INSERT INTO tax_lots VALUES (:lot_id,:asset,:account_id,:acquired_at,:acquisition_id,"
                               ":original_quantity,:remaining_quantity,:acquisition_cost_eur,:unit,:acquisition_fee_eur,"
                               ":remaining_cost_eur,:cost_missing)"), {**lot.__dict__, "unit": lot.unit_cost_eur})
            for d in res.disposals:
                c.execute(text("INSERT INTO tax_disposals VALUES (:disposal_id,:trade_id,:lot_id,:asset,:account_id,"
                               ":quantity,:acquired_at,:disposed_at,:holding_period_days,:acquisition_cost_eur,"
                               ":proceeds_eur,:disposal_fee_eur,:realized_pnl_eur,:tax_relevant,:tax_regime,:tax_year,"
                               ":calculation_version,:kind,:warning)"), d.__dict__)
            input_hash = hashlib.sha256(json.dumps([e.__dict__ for e in ex] + [m.__dict__ for m in mv],
                                                   default=str, sort_keys=True).encode()).hexdigest()
            digest = res.digest()
            c.execute(text("INSERT INTO calc_runs(calculation_version, input_hash, result_hash, warnings) "
                           "VALUES (:v,:i,:r,CAST(:w AS jsonb))"),
                      {"v": eng.CALC_VERSION, "i": input_hash, "r": digest, "w": json.dumps(res.warnings)})
        return {"calculation_version": eng.CALC_VERSION, "input_hash": input_hash, "result_hash": digest,
                "lots": len(res.lots), "disposals": len(res.disposals), "warnings": res.warnings}

    def balances_at(self, at: datetime) -> dict:
        with self.engine.connect() as c:
            ex, mv = self.load_inputs(c)
        res = eng.compute(ex, mv, cutoff=at)
        out: dict[str, dict] = {}
        for (asset, acc), qty in eng.balances_from(res).items():
            if qty:
                out.setdefault(acc, {})[asset] = fmt(qty)
        return {"as_of": iso(at), "balances": out, "warnings": res.warnings}

    # --- Berichte -----------------------------------------------------------------------------
    def summary(self, year: int) -> dict:
        self.recalculate()
        with self.engine.connect() as c:
            ds = c.execute(text("SELECT * FROM tax_disposals WHERE tax_year=:y"), {"y": year}).all()
            n_exec = c.execute(text("SELECT count(*) FROM trade_executions WHERE extract(year FROM executed_at AT TIME "
                                    "ZONE 'Europe/Berlin')=:y"), {"y": year}).scalar()
            fees = c.execute(text("SELECT coalesce(sum(fee_value_eur),0) FROM trade_executions WHERE extract(year FROM "
                                  "executed_at AT TIME ZONE 'Europe/Berlin')=:y"), {"y": year}).scalar()
            warns = c.execute(text("SELECT warnings FROM calc_runs ORDER BY id DESC LIMIT 1")).scalar() or []
        taxable = [d for d in ds if d.tax_relevant]
        pos = sum((Decimal(d.realized_pnl_eur) for d in taxable if d.realized_pnl_eur > 0), Decimal(0))
        neg = sum((Decimal(d.realized_pnl_eur) for d in taxable if d.realized_pnl_eur < 0), Decimal(0))
        outside = sum((Decimal(d.realized_pnl_eur) for d in ds if not d.tax_relevant), Decimal(0))
        per_asset: dict[str, Decimal] = {}
        for d in taxable:
            per_asset[d.asset] = per_asset.get(d.asset, Decimal(0)) + Decimal(d.realized_pnl_eur)
        net = pos + neg
        note = None
        if 0 < net < FREIGRENZE_EUR:
            note = ("Nettogewinn unter der Freigrenze von 1.000 EUR - steuerfrei, sofern keine weiteren privaten "
                    "Veraeusserungsgeschaefte die Grenze erreichen (Freigrenze gilt fuer alle zusammen)")
        r2 = lambda v: fmt(round_to(v, 2))  # noqa: E731
        return {"tax_year": year, "calculation_version": eng.CALC_VERSION,
                "taxable_net_gain_eur": r2(net), "trade_executions": n_exec, "positive_results_eur": r2(pos),
                "negative_results_eur": r2(neg), "outside_holding_period_eur": r2(outside),
                "fees_considered_eur": r2(Decimal(fees)), "by_asset_eur": {k: r2(v) for k, v in sorted(per_asset.items())},
                "freigrenze_eur": "1000", "freigrenze_note": note, "warnings": warns,
                "disclaimer": "Keine Steuerberatung. Einordnung mit einem Steuerberater pruefen."}

    def export_zip(self, year: int) -> bytes:
        summary = self.summary(year)
        files: dict[str, str] = {}
        with self.engine.connect() as c:
            def q(sql, **p):
                return [dict(r._mapping) for r in c.execute(text(sql), p)]
            ds = q("SELECT * FROM tax_disposals WHERE tax_year=:y ORDER BY disposed_at, disposal_id", y=year)
            files["reports/annual-summary.csv"] = _csv([{k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                                                         for k, v in summary.items()}])
            files["reports/taxable-disposals.csv"] = _csv([d for d in ds if d["tax_relevant"]])
            files["reports/non-taxable-disposals.csv"] = _csv([d for d in ds if not d["tax_relevant"]])
            files["reports/trading-fees.csv"] = _csv(q(
                "SELECT executed_at, exchange, trade_id, symbol, side, fee_asset, fee_quantity, fee_value_eur FROM "
                "trade_executions WHERE fee_quantity > 0 AND extract(year FROM executed_at AT TIME ZONE 'Europe/Berlin')=:y "
                "ORDER BY executed_at", y=year))
            files["reports/asset-summary.csv"] = _csv([{"asset": k, "result_eur": v}
                                                       for k, v in summary["by_asset_eur"].items()])
            files["ledger/trade-executions.csv"] = _csv(q(
                "SELECT * FROM trade_executions WHERE extract(year FROM executed_at AT TIME ZONE 'Europe/Berlin')=:y "
                "ORDER BY executed_at", y=year))
            files["ledger/asset-movements.csv"] = _csv(q(
                "SELECT * FROM asset_movements WHERE extract(year FROM occurred_at AT TIME ZONE 'Europe/Berlin')=:y "
                "ORDER BY occurred_at", y=year))
            files["ledger/market-valuations.csv"] = _csv(q(
                "SELECT * FROM market_valuations WHERE extract(year FROM valuation_timestamp AT TIME ZONE "
                "'Europe/Berlin')=:y ORDER BY valuation_timestamp", y=year))
            files["ledger/closing-tax-lots.csv"] = _csv(q("SELECT * FROM tax_lots WHERE remaining_quantity > 0 "
                                                          "ORDER BY asset, acquired_at"))
        files["methodology.md"] = METHODOLOGY
        # TODO: tax-report-YYYY.pdf, opening-tax-lots, reconciliation/*, evidence/* (siehe docs/status.md)
        checksums = "".join(f"{hashlib.sha256(v.encode()).hexdigest()}  {k}\n" for k, v in sorted(files.items()))
        manifest = {"tax_year": year, "generated_at": iso(datetime.now(UTC)), "calculation_version": eng.CALC_VERSION,
                    "files": sorted(files)}
        buf = io.BytesIO()
        root = f"tax-report-DE-{year}/"
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in files.items():
                z.writestr(root + k, v)
            z.writestr(root + "checksums.sha256", checksums)
            z.writestr(root + "manifest.json", json.dumps(manifest, indent=2))
        return buf.getvalue()


def _csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()), delimiter=";")
    w.writeheader()
    for r in rows:
        w.writerow({k: (iso(v) if isinstance(v, datetime) else fmt(v) if isinstance(v, Decimal) else v)
                    for k, v in r.items()})
    return out.getvalue()


METHODOLOGY = f"""# Methodendokumentation tax_ledger

- Regelwerk: {eng.CALC_VERSION} (private Veraeusserungsgeschaefte, § 23 EStG, Privatvermoegen).
- Verbrauchsfolge: FIFO je Kryptowert und Konto (walletbezogen).
- Bewertung: zeitpunktbezogen mit Binance-Minutenkursen (Mid aus bid/ask): Asset/USDC geteilt durch EUR/USDC.
  USDC wird nicht pauschal USD gleichgesetzt. Verwendete Kurse stehen in ledger/market-valuations.csv.
- Gebuehren in BNB: eigene Veraeusserung von BNB; der EUR-Wert wird dem Geschaeft als Anschaffungsneben- bzw.
  Veraeusserungskosten zugeordnet (keine doppelte Beruecksichtigung).
- Haltefrist: kalenderbasiert in deutscher Ortszeit; Veraeusserung bis einschliesslich Jahrestag ist steuerpflichtig.
- Freigrenze 1.000 EUR je Person und Jahr fuer alle privaten Veraeusserungsgeschaefte zusammen.
- Manuelle Buchungen und fehlende Kurse/Anschaffungsdaten sind in den Warnungen und Spalten warning gekennzeichnet.
- Keine Steuerberatung.
"""
