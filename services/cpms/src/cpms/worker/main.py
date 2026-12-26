"""CPMS-Worker: genau eine Instanz. Ein Takt (tick) alle WORKER_TICK_SEC Sekunden.

Reihenfolge je Takt: Heartbeat -> (Start: offene Orders klaeren, Abgleich) -> Steuerbefehle -> Marktzustand
(stuendlich) -> RISK_OFF und Stops (je neue Minute) -> offene Orders -> Signale -> Abgleich (5 min) -> NAV ->
Postausgang. Es gibt keinen Zustand, in dem eine offene Position unbewacht bleibt (auch nicht bei PAUSED).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Engine

from cpms_common.decimals import floor_to_step, fmt
from cpms_common.quotes import QuoteReader
from cpms_common.symbols import to_binance
from cpms_common.timeutil import utcnow

from .. import repo
from ..execution.cexe_client import CexeClient, CexeTimeout, CexeUnreachable
from ..execution.orders import OrderManager
from ..outbox.dispatch import dispatch
from ..params import RiskParams, load_params
from ..portfolio import evaluate_risk_state, peak_and_drawdown, position_risk, snapshot
from ..reconcile.reconcile import reconcile
from ..risk import market as mkt
from ..risk.checks import LongContext, SignalView, evaluate_long
from ..risk.gate import GateInput
from ..risk.mathd import ln
from ..risk.sizing import SizeInput, d_init
from ..settings import Settings
from ..stops import engine as stops

log = logging.getLogger("cpms.worker")


class Worker:
    def __init__(self, settings: Settings, engine: Engine, quotes_engine: Engine, cexe: CexeClient,
                 tax_http: httpx.Client | None = None, clock: Callable[[], datetime] = utcnow):
        self.s = settings
        self.engine = engine
        self.quotes = QuoteReader(quotes_engine)
        self.cexe = cexe
        self.tax_http = tax_http
        self.clock = clock
        self.om = OrderManager(engine, cexe, self.quotes, settings, clock)
        self.started = False
        self.last_reconcile: datetime | None = None
        self.last_nav: datetime | None = None
        self.market_hour: datetime | None = None
        self.cexe_ready = False
        self.cexe_checked: datetime | None = None
        self.symbols = [s for s in settings.allowed_symbols if s != "BNB"]

    # ------------------------------------------------------------------------------------
    def run_forever(self) -> None:
        log.info("Worker startet, Symbole %s", self.symbols)
        while True:
            t0 = time.monotonic()
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - Worker darf nie sterben, Fehler werden gemeldet
                log.exception("Fehler im Takt")
                try:
                    with self.engine.begin() as c:
                        repo.alert(c, "ERROR", "WORKER_EXCEPTION", "Fehler im Worker-Takt (siehe Log)",
                                   dedupe_key="worker_exception")
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(max(0.2, self.s.tick_sec - (time.monotonic() - t0)))

    def tick(self) -> None:
        now = self.clock()
        with self.engine.begin() as c:
            repo.kv_set(c, "worker_heartbeat", now.isoformat())
        if not self.started:
            self.startup(now)
        self.check_cexe(now)
        self.controls(now)
        self.update_market(now)
        price_ok = self.process_prices(now)
        self.om.poll_open()
        self.process_signals(now, price_ok)
        with self.engine.connect() as c:
            requested = repo.kv_get(c, "reconcile_requested", False)
        if requested or self.last_reconcile is None or \
                (now - self.last_reconcile).total_seconds() >= self.s.reconcile_every_sec:
            self.do_reconcile(now)
        if self.last_nav is None or (now - self.last_nav).total_seconds() >= self.s.nav_every_sec:
            self.nav_snapshot(now, price_ok)
        dispatch(self.engine, self.tax_http, self.cexe, now, self.s.outbox_alert_after_sec)

    def startup(self, now: datetime) -> None:
        """Vor neuen Signalen: CEXE-Konfiguration laden, ungeklaerte Orders klaeren, Bestand abgleichen."""
        self.om.load_cexe_config()
        self.om.poll_open()
        self.do_reconcile(now)
        self.update_market(now, force=True)
        self.started = True

    def check_cexe(self, now: datetime) -> None:
        if self.cexe_checked and (now - self.cexe_checked).total_seconds() < 30:
            return
        self.cexe_checked = now
        try:
            r = self.cexe.ready()
            self.cexe_ready = r.status_code == 200
            mode = r.body.get("mode") if isinstance(r.body, dict) else None
        except (CexeTimeout, CexeUnreachable):
            self.cexe_ready, mode = False, None
        if mode:
            with self.engine.begin() as c:
                if repo.kv_get(c, "cexe_mode") != mode:
                    repo.kv_set(c, "cexe_mode", mode)

    def do_reconcile(self, now: datetime) -> None:
        reconcile(self.engine, self.cexe, self.om, self.quotes, self.symbols, now)
        self.last_reconcile = now

    # --- Steuerbefehle ---------------------------------------------------------------------
    def controls(self, now: datetime) -> None:
        with self.engine.begin() as c:
            cmds = c.execute(text("SELECT * FROM control_commands WHERE status='PENDING' ORDER BY id FOR UPDATE")).all()
            for cmd in cmds:
                c.execute(text("UPDATE control_commands SET status='DONE', done_at=:n WHERE id=:i"),
                          {"n": now, "i": cmd.id})
        for cmd in cmds:
            if cmd.command == "RECONCILE":
                self.do_reconcile(now)
            elif cmd.command in ("FLATTEN_ALL", "FLATTEN_SYMBOL"):
                with self.engine.connect() as c:
                    sql = "SELECT id FROM positions WHERE state='OPEN'"
                    params = {}
                    if cmd.command == "FLATTEN_SYMBOL":
                        sql += " AND symbol=:s"
                        params["s"] = cmd.symbol
                    ids = [r.id for r in c.execute(text(sql), params)]
                for pid in ids:
                    self.trigger_exit(pid, "MANUAL", "EXIT_MANUAL", now, source="MANUAL")

    # --- Marktzustand -------------------------------------------------------------------------
    def update_market(self, now: datetime, force: bool = False) -> None:
        hour = now.replace(minute=0, second=0, microsecond=0)
        if not force and self.market_hour == hour:
            return
        with self.engine.connect() as c:
            p = load_params(c)
        hours = (p.vol_ref_days + p.vol_seed_days + 2) * 24
        sig, S, sbar = {}, {}, {}
        for sym in sorted(set(self.symbols) | {"BTC"}):
            closes = self.quotes.hourly_closes(to_binance(sym), now, hours)
            v = mkt.compute_vol(closes, p)
            if v:
                sig[sym], S[sym], sbar[sym] = v.sigma_h, v.S, v.sigma_bar
        T = None
        if "BTC" in sig:
            T = mkt.compute_trend(self.quotes.hourly_closes("BTCUSDC", now, 200), sig["BTC"], now, p)
        with self.engine.begin() as c:
            prev = repo.kv_get(c, "market", {}) or {}
            repo.kv_set(c, "market", {**prev, "hour": hour.isoformat(), "T": str(T) if T is not None else None,
                                      "label": mkt.trend_label(T), "sigma": {k: str(v) for k, v in sig.items()},
                                      "S": {k: str(v) for k, v in S.items()},
                                      "sigma_bar": {k: str(v) for k, v in sbar.items()}})
            for sym in sig:
                c.execute(text("INSERT INTO market_state(hour, symbol, sigma_h, s, trend_t) VALUES (:h,:s,:sg,:S,:t) "
                               "ON CONFLICT (hour, symbol) DO UPDATE SET sigma_h=EXCLUDED.sigma_h, s=EXCLUDED.s, "
                               "trend_t=EXCLUDED.trend_t"),
                          {"h": hour, "s": sym, "sg": sig[sym], "S": S[sym], "t": T})
            if T is None:
                repo.alert(c, "WARN", "TREND_UNKNOWN", "Trend T unbekannt (zu wenig BTC-Stundenwerte) - keine Kaeufe",
                           dedupe_key="trend_unknown")
        self.market_hour = hour

    def _market(self) -> tuple[Decimal | None, dict[str, Decimal], dict[str, Decimal], bool]:
        with self.engine.connect() as c:
            m = repo.kv_get(c, "market", {}) or {}
            ro = repo.kv_get(c, "risk_off", {}) or {}
        T = Decimal(m["T"]) if m.get("T") is not None else None
        return (T, {k: Decimal(v) for k, v in (m.get("S") or {}).items()},
                {k: Decimal(v) for k, v in (m.get("sigma") or {}).items()}, bool(ro.get("active")))

    # --- Kurse: RISK_OFF und Stops -------------------------------------------------------------
    def process_prices(self, now: datetime) -> bool:
        with self.engine.connect() as c:
            p = load_params(c)
        btc = self.quotes.latest("BTCUSDC")
        price_ok = btc is not None and self._age(btc, now) <= p.max_price_age_s
        if not price_ok:
            with self.engine.begin() as c:
                repo.alert(c, "ERROR", "PRICE_STALE", "Kurse veraltet oder fehlen - keine Kaeufe, Stops eingefroren",
                           dedupe_key="price_stale")
        else:
            self.update_risk_off(now, btc, p)
        T, S, _sig, risk_off = self._market()
        with self.engine.connect() as c:
            positions = c.execute(text("SELECT id FROM positions WHERE state='OPEN' ORDER BY id")).all()
        for row in positions:
            self.process_position_stop(row.id, now, T, S, risk_off)
        return price_ok

    @staticmethod
    def _age(q, now: datetime) -> float:
        ref = q.fetched_at or (q.minute + timedelta(seconds=59))
        return (now - ref).total_seconds()

    def update_risk_off(self, now: datetime, btc, p: RiskParams) -> None:
        _T, _S, sig, _ = self._market()
        sigma = sig.get("BTC")
        if not sigma:
            return
        mins = self.quotes.minutes("BTCUSDC", now - timedelta(hours=24), now)
        if not mins:
            return
        mid = btc.mid
        max60 = max(q.mid for q in mins if q.minute > now - timedelta(minutes=60)) if any(
            q.minute > now - timedelta(minutes=60) for q in mins) else mid
        max24 = max(q.mid for q in mins)
        hits = mkt.risk_off_triggered(mid, max60, max24, sigma, p)
        with self.engine.begin() as c:
            ro = repo.kv_get(c, "risk_off", {}) or {}
            active = bool(ro.get("active"))
            if hits and not active:
                ro = {"active": True, "since": now.isoformat(), "reasons": hits}
                repo.alert(c, "CRITICAL", "RISK_OFF", f"Crash-Notbremse: {', '.join(hits)} - Stops werden eng gezogen, "
                           "keine Kaeufe", {"reasons": hits})
            elif active:
                since = datetime.fromisoformat(ro["since"])
                if not hits and now - since >= timedelta(hours=p.risk_off_min_h):
                    ro = {"active": False, "ended": now.isoformat()}
                    repo.alert(c, "INFO", "RISK_OFF_END", "Notbremse beendet")
            repo.kv_set(c, "risk_off", ro)

    def process_position_stop(self, pid: int, now: datetime, T: Decimal | None, S_map: dict, risk_off: bool) -> None:
        trigger = None
        with self.engine.begin() as c:
            pos = c.execute(text("SELECT * FROM positions WHERE id=:p FOR UPDATE"), {"p": pid}).first()
            if pos is None or pos.state != "OPEN" or pos.stop_price is None:
                return
            p = load_params(c, pos.params_version)
            q = self.quotes.latest(to_binance(pos.symbol))
            if q is None or self._age(q, now) > p.max_price_age_s:
                repo.alert(c, "ERROR", "FEED_DEAD", f"Kein frischer Kurs fuer {pos.symbol}: Stop weder bewegt noch "
                           "ausgeloest", {"symbol": pos.symbol}, dedupe_key=f"feed:{pos.symbol}")
                return
            S = S_map.get(pos.symbol) or (Decimal(pos.s_entry) if pos.s_entry else None)
            if S is None:
                return
            Tv = T if T is not None else Decimal(0)
            start = pos.last_minute or pos.opened_at.replace(second=0, microsecond=0)
            mins = self.quotes.minutes(to_binance(pos.symbol), start, q.minute, source="ticker") or [q]
            state = stops.StopState(Decimal(pos.avg_entry_price), Decimal(pos.high_water_price or pos.avg_entry_price),
                                    Decimal(pos.stop_price), pos.stop_kind or "INITIAL")
            old_stop, kind_before, g = state.stop, state.kind, Decimal(0)
            for m in mins:
                if stops.triggered(m.bid, state.stop):
                    trigger = (stops.exit_reason_for(state.kind), m.bid)
                    break
                u = stops.update(state, m.bid, S, Tv, p, risk_off=risk_off)
                state, g = u.state, u.g
            c.execute(text("UPDATE positions SET high_water_price=:h, stop_price=:s, stop_kind=:k, last_minute=:m, "
                           "updated_at=now() WHERE id=:p"),
                      {"h": state.high, "s": state.stop, "k": state.kind, "m": q.minute, "p": pid})
            if state.stop > old_stop:
                repo.event(c, pid, "STOP_RAISED", {"from": fmt(old_stop), "to": fmt(state.stop), "kind": state.kind,
                                                   "bid": fmt(q.bid)})
            if trigger is None and stops.triggered(q.bid, state.stop):
                trigger = (stops.exit_reason_for(state.kind), q.bid)
            if trigger is None and pos.last_entry_at:
                g = stops.gain_in_S(state.high, state.entry, S)
                if stops.time_stop_due(pos.last_entry_at, now, g, p):
                    trigger = ("TIME_STOP", q.bid)
            del kind_before
        if trigger:
            self.trigger_exit(pid, trigger[0], "EXIT_STOP", now)

    def trigger_exit(self, pid: int, exit_reason: str, intent: str, now: datetime, source: str = "SYSTEM") -> None:
        with self.engine.begin() as c:
            pos = c.execute(text("SELECT * FROM positions WHERE id=:p FOR UPDATE"), {"p": pid}).first()
            if pos.state != "OPEN":
                return
            info = self.om.product(pos.symbol)
            acct = repo.kv_get(c, "account", {}) or {}
            have = Decimal((acct.get("balances") or {}).get(pos.symbol, pos.qty))
            base = floor_to_step(min(Decimal(pos.qty), have), info.step_size)
            if base <= 0:
                repo.alert(c, "ERROR", "EXIT_NOT_POSSIBLE", f"{pos.symbol}: keine verkaufbare Menge", {"position_id": pid},
                           dedupe_key=f"exit_np:{pid}")
                return
            c.execute(text("UPDATE positions SET state='EXIT_PENDING', exit_reason=:r, updated_at=now() WHERE id=:p"),
                      {"r": exit_reason, "p": pid})
            repo.event(c, pid, "EXIT_TRIGGERED", {"exit_reason": exit_reason, "qty": fmt(base)}, source=source)
            n = c.execute(text("SELECT count(*) FROM orders WHERE position_id=:p AND side='SELL'"), {"p": pid}).scalar()
            oid = self.om.create(c, key=f"pos{pid}:exit:{n + 1}", position_id=pid, symbol=pos.symbol, side="SELL",
                                 order_type="MARKET", intent=intent, base=base, exit_reason=exit_reason)
        log.info("Ausstieg %s (%s), Order %s", pos.symbol, exit_reason, oid)
        self.om.send(oid)

    # --- Signale ------------------------------------------------------------------------------
    def process_signals(self, now: datetime, price_ok: bool) -> None:
        with self.engine.connect() as c:
            pending = c.execute(text("SELECT * FROM signals WHERE status='PENDING' ORDER BY id LIMIT 100")).all()
        for sig in pending:
            try:
                self.decide(sig, now)
            except Exception:  # noqa: BLE001
                log.exception("Signal %s", sig.signal_id)
                with self.engine.begin() as c:
                    self._set_signal(c, sig.id, now, "REJECTED", "EXEC_ERROR", "EXCEPTION", None)

    @staticmethod
    def _set_signal(c, sid: int, now: datetime, status: str, reason: str | None, internal: str | None,
                    detail: str | None, position_id=None, order_id=None) -> None:
        c.execute(text("UPDATE signals SET status=:st, reason_code=:r, internal_reason=:ir, internal_detail=:d, "
                       "decided_at=:n, position_id=coalesce(:p, position_id), order_id=coalesce(:o, order_id) "
                       "WHERE id=:i"),
                  {"st": status, "r": reason, "ir": internal, "d": detail, "n": now, "p": position_id,
                   "o": order_id, "i": sid})

    def decide(self, sig, now: datetime) -> None:
        symbol = sig.symbol
        with self.engine.connect() as c:
            active = c.execute(text("SELECT * FROM positions WHERE symbol=:s AND state IN "
                                    "('ENTRY_PENDING','OPEN','EXIT_PENDING','ERROR')"), {"s": symbol}).first()
            running = c.execute(text("SELECT status FROM orders WHERE symbol=:s AND NOT finalized"),
                                {"s": symbol}).all()
        # Je Symbol nacheinander: solange eine Order normal laeuft, warten (Signal bleibt PENDING)
        if running and all(r.status in ("NEW", "SUBMITTED", "PARTIALLY_FILLED") for r in running):
            p = RiskParams()
            if (now - sig.signal_ts).total_seconds() <= p.max_signal_age_s:
                return
        if sig.side == "SHORT":
            with self.engine.begin() as c:
                if active is None or active.state in ("EXIT_PENDING",):
                    self._set_signal(c, sig.id, now, "NOOP", "NO_POSITION", None, None)
                    return
                if active.state != "OPEN" or running:
                    self._set_signal(c, sig.id, now, "REJECTED", "POSITION_BUSY", None, None)
                    return
                self._set_signal(c, sig.id, now, "ACCEPTED", None, None, None, position_id=active.id)
            self.trigger_exit(active.id, "SHORT_SIGNAL", "EXIT_SIGNAL", now)
            return
        self.decide_long(sig, now, active, bool(running))

    def decide_long(self, sig, now: datetime, active, busy: bool) -> None:
        with self.engine.connect() as c:
            p = load_params(c)
            snap = snapshot(c, self.quotes, p)
            _peak, dd = peak_and_drawdown(c, snap.equity) if snap.equity > 0 else (Decimal(0), Decimal(0))
            state = repo.kv_get(c, "risk_state", "ACTIVE")
            last_rec = repo.kv_get(c, "last_reconcile", {}) or {}
            locks = repo.product_locks(c)
            last_buy = c.execute(text("SELECT max(f.ts) FROM fills f JOIN orders o ON o.id=f.order_id "
                                      "WHERE o.symbol=:s AND o.side='BUY'"), {"s": sig.symbol}).scalar()
        T, S_map, sig_map, risk_off = self._market()
        q = self.quotes.latest(to_binance(sig.symbol)) if sig.symbol.isalnum() else None
        S = S_map.get(sig.symbol)
        asset_val = snap.by_symbol.get(sig.symbol, {}).get("value", Decimal(0))
        size_in = None
        if S is not None and T is not None and q is not None:
            stop_dist, asset_risk = None, Decimal(0)
            if active is not None and active.state == "OPEN":
                new_stop = stops.topup_stop(Decimal(active.stop_price), q.ask, S, T, p)
                stop_dist = max(p.d_min, 1 - new_stop / q.ask)
                # Risiko des vorhandenen Bestands bis zum (ggf. angehobenen) Stop
                asset_risk = position_risk(Decimal(active.qty), Decimal(active.avg_entry_price), new_stop, p)
            hint = None
            if isinstance(sig.metrics, dict) and sig.metrics.get("size_hint_usdc"):
                hint = Decimal(str(sig.metrics["size_hint_usdc"]))
            size_in = SizeInput(equity=snap.equity, T=T, S=S, usdc_free=snap.usdc_free,
                                usdc_in_flight=snap.usdc_in_flight, asset_value=asset_val,
                                total_exposure=snap.crypto_value, open_risk=snap.open_risk, drawdown=dd,
                                size_hint=hint, downgrade=sig.validation == "DOWNGRADE", stop_distance=stop_dist,
                                asset_risk=asset_risk)
        gate = self._gate_input(sig.symbol, q, now, T, S, sig_map) if q is not None and S is not None and T is not None \
            else None
        ctx = LongContext(
            now=now, allowed_symbols=set(self.symbols), risk_state=state, cexe_ready=self.cexe_ready,
            reconcile_ok=bool(last_rec.get("ok")), product_locked=sig.symbol in locks, busy=busy,
            last_buy_at=last_buy, open_positions=snap.open_positions,
            has_position=active is not None and active.state == "OPEN",
            bid=q.bid if q else None, ask=q.ask if q else None, quote_age_s=self._age(q, now) if q else None,
            T=T, S=S, risk_off=risk_off, size=size_in, gate=gate)
        if ctx.has_position:
            ctx.pos_qty, ctx.pos_cost = Decimal(active.qty), Decimal(active.cost_usdc)
        if active is not None and active.state != "OPEN":
            ctx.busy = True
        view = SignalView(sig.signal_id, sig.symbol, sig.side, sig.signal_ts, sig.received_at, sig.ttl_sec,
                          sig.validation)
        d = evaluate_long(view, ctx, p)
        if d.status != "ACCEPTED":
            with self.engine.begin() as c:
                self._set_signal(c, sig.id, now, d.status, d.reason_code, d.internal_reason, d.internal_detail)
            if d.internal_reason and d.internal_reason.startswith("BULL_TRAP"):
                log.info("Signal %s verworfen: %s (%s)", sig.signal_id, d.internal_reason, d.internal_detail)
            return
        size = d.size.size
        limit = (q.ask * (1 + p.buy_slippage_pct)).quantize(Decimal("0.00000001"))
        with self.engine.begin() as c:
            if active is None:
                pid = c.execute(text("INSERT INTO positions(symbol, state, entry_signal_id, params_version, s_entry, "
                                     "sigma_bar) VALUES (:s, 'ENTRY_PENDING', :sid, :v, :S, :sb) RETURNING id"),
                                {"s": sig.symbol, "sid": sig.signal_id, "v": p.version, "S": S,
                                 "sb": mkt.sigma_per_bar(S, p)}).scalar()
                intent = "ENTRY"
            else:
                pid, intent = active.id, "TOPUP"
            oid = self.om.create(c, key=f"{sig.strategy or 'na'}:{sig.signal_id}:{intent}:1", position_id=pid,
                                 signal_id=sig.signal_id, symbol=sig.symbol, side="BUY", order_type="LIMIT_IOC",
                                 intent=intent, quote=size, limit=limit, tif=30)
            self._set_signal(c, sig.id, now, "ACCEPTED", None, None,
                             f"size={size} binding={d.size.binding} d={d.size.d:.5f}", position_id=pid, order_id=oid)
        log.info("Signal %s angenommen: %s %s fuer %s USDC (Limit %s)", sig.signal_id, intent, sig.symbol, size, limit)
        self.om.send(oid)

    def _gate_input(self, symbol: str, q, now: datetime, T: Decimal, S: Decimal, sig_map: dict) -> GateInput:
        bsym = to_binance(symbol)
        closes = self.quotes.hourly_closes(bsym, now, 48)
        ema24 = mkt.ema([c for _, c in closes], 24)[-1] if closes else None
        mins = self.quotes.minutes(bsym, now - timedelta(hours=24), now)
        w = now - timedelta(hours=2)
        last = [m.mid for m in mins if m.minute > w]
        prior = [m.mid for m in mins if m.minute <= w]
        ago = [m for m in mins if m.minute <= now - timedelta(minutes=60)]
        coin_chg = ln(q.mid / ago[-1].mid) if ago else None
        btc_chg = None
        if symbol != "BTC":
            bq = self.quotes.latest("BTCUSDC")
            bmins = self.quotes.minutes("BTCUSDC", now - timedelta(minutes=70), now - timedelta(minutes=60))
            if bq and bmins:
                btc_chg = ln(bq.mid / bmins[-1].mid)
        spreads = [m.spread_pct for m in mins if m.source == "ticker"]
        return GateInput(is_btc=symbol == "BTC", mid_now=q.mid, ema24=ema24, sigma_h=sig_map.get(symbol, Decimal(0)),
                         S=S, T=T, high_last_window=max(last) if last else None, high_prior=max(prior) if prior else None,
                         coin_change_60m=coin_chg, btc_change_60m=btc_chg, sigma_btc=sig_map.get("BTC"),
                         spread_now=q.spread_pct, spreads_24h=spreads)

    # --- NAV und Risikozustand -------------------------------------------------------------------
    def nav_snapshot(self, now: datetime, price_ok: bool) -> None:
        with self.engine.begin() as c:
            p = load_params(c)
            snap = snapshot(c, self.quotes, p)
            peak, dd = peak_and_drawdown(c, snap.equity)
            state, reason = evaluate_risk_state(c, now, snap, p, price_ok=price_ok, cexe_ready=self.cexe_ready)
            if repo.kv_get(c, "risk_state") != state:
                repo.alert(c, "WARN" if state != "ACTIVE" else "INFO", "RISK_STATE", f"Risikozustand {state}: {reason}")
            repo.kv_set(c, "risk_state", state)
            repo.kv_set(c, "risk_state_reason", reason)
            c.execute(text("INSERT INTO nav_snapshots(ts, usdc_free, crypto_value, nav, invested_pct, drawdown_pct, "
                           "risk_used) VALUES (:t,:u,:c,:n,:i,:d,:r) ON CONFLICT (ts) DO NOTHING"),
                      {"t": now, "u": snap.usdc_free, "c": snap.crypto_value, "n": snap.equity,
                       "i": snap.invested_pct, "d": dd * 100, "r": snap.open_risk})
        self.last_nav = now


__all__ = ["Worker", "d_init"]
