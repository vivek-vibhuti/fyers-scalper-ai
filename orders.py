"""Real Fyers order execution with hard safety gates.

An order is placed only when ALL of these hold:
  1. config orders.enabled: true
  2. CLI --trade-live AND --yes (explicit confirmation)
  3. the fresh signal passes the AI meta-filter (P >= min_ai_prob)
  4. no position already open, trades today < max_trades_per_day
  5. premium exposure (ltp x qty) <= max_premium_inr
  6. ATM option symbol + LTP + lot size are known

Every attempt is logged to outputs/orders_log.csv; state (open position,
trades today) survives restarts via outputs/orders_state.json.

Requires a Fyers TRADING app (static IP) with Order Placement permission.
Paper mode remains the default: use main.py --scalper-live.
"""
from __future__ import annotations

import csv
import json
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from ai_model import train_and_score
from ict import next_higher_bias
from strategy import analyse_candles

LOG_COLUMNS = [
    "logged_at", "instrument", "direction", "symbol", "qty", "premium",
    "stop_loss_premium", "take_profit_premium", "order_id", "status", "message", "ai_prob",
]


@dataclass
class OrderLimits:
    lots: int = 1
    product_type: str = "INTRADAY"
    max_trades_per_day: int = 3
    max_premium_inr: float = 5000.0
    premium_sl_pct: float = 35.0
    rr_target: float = 1.5
    min_ai_prob: float = 0.60
    require_confirmation: bool = True

    @classmethod
    def from_config(cls, cfg: dict) -> "OrderLimits":
        cfg = cfg or {}
        return cls(
            lots=int(cfg.get("lots", 1)),
            product_type=str(cfg.get("product_type", "INTRADAY")),
            max_trades_per_day=int(cfg.get("max_trades_per_day", 3)),
            max_premium_inr=float(cfg.get("max_premium_inr", 5000)),
            premium_sl_pct=float(cfg.get("premium_sl_pct", 35)),
            rr_target=float(cfg.get("rr_target", 1.5)),
            min_ai_prob=float(cfg.get("min_ai_prob", 0.60)),
            require_confirmation=bool(cfg.get("require_confirmation", True)),
        )


def _round_tick(price: float, tick: float = 0.05) -> float:
    return round(round(float(price) / tick) * tick, 2)


class RealOrderExecutor:
    def __init__(self, broker, limits: OrderLimits, state_path: Path, log_path: Path,
                 dry_run: bool = True):
        self.broker = broker
        self.limits = limits
        self.state_path = Path(state_path)
        self.log_path = Path(log_path)
        self.dry_run = dry_run
        self.state = self._load_state()

    # ---- state ----
    def _load_state(self) -> dict:
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {"date": data.get("date", ""), "trades": int(data.get("trades", 0)),
                            "open": data.get("open")}
        except Exception:
            pass
        return {"date": "", "trades": 0, "open": None}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def _roll_day(self) -> None:
        today = date.today().isoformat()
        if self.state.get("date") != today:
            self.state = {"date": today, "trades": 0, "open": None}
            self._save_state()

    # ---- logging ----
    def _log(self, row: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self.log_path.exists()
        with open(self.log_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
            if new_file:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in LOG_COLUMNS})

    # ---- main entry ----
    def maybe_enter(self, signal: pd.Series, option_info: dict, lot_size: int | None,
                    ai_prob: float | None) -> dict | None:
        """Try to place one REAL option-buy order for a fresh signal."""
        self._roll_day()
        instrument = str(signal.get("instrument", ""))
        direction = str(signal.get("direction", ""))
        symbol = option_info.get("atm_ce_symbol" if direction == "CE" else "atm_pe_symbol")
        premium = option_info.get("atm_ce_ltp" if direction == "CE" else "atm_pe_ltp")
        delta = option_info.get("atm_ce_delta" if direction == "CE" else "atm_pe_delta")
        base = {"logged_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                "instrument": instrument, "direction": direction, "symbol": symbol or "",
                "ai_prob": f"{float(ai_prob):.3f}" if ai_prob is not None and pd.notna(ai_prob) else ""}

        # gate: one position at a time (state plus broker truth)
        open_pos = self.state.get("open")
        if open_pos:
            try:
                still_open = self.broker.net_position_qty(open_pos.get("symbol", "")) != 0
            except Exception:
                still_open = True  # cannot verify -> stay locked
            if still_open:
                return None
            self.state["open"] = None
            self._save_state()

        rejects = []
        if self.state.get("trades", 0) >= self.limits.max_trades_per_day:
            rejects.append("daily trade cap")
        if not symbol or premium in (None, 0) or pd.isna(premium):
            rejects.append("ATM option info missing")
        if not lot_size or int(lot_size) <= 0:
            rejects.append("lot size unknown")
        if ai_prob is None or pd.isna(ai_prob):
            rejects.append("no AI probability (warm-up or unmodelled bar)")
        elif float(ai_prob) < self.limits.min_ai_prob:
            rejects.append(f"AI prob {float(ai_prob):.2f} < {self.limits.min_ai_prob:.2f}")
        if rejects:
            self._log({**base, "status": "SKIPPED", "message": "; ".join(rejects),
                       "premium": premium if premium is not None else ""})
            return None

        qty = int(self.limits.lots) * int(lot_size)
        premium = float(premium)
        exposure = premium * qty
        if exposure > self.limits.max_premium_inr:
            self._log({**base, "qty": qty, "premium": premium, "status": "SKIPPED",
                       "message": f"exposure {exposure:.0f} > max {self.limits.max_premium_inr:.0f} INR"})
            return None

        sl_prem = _round_tick(premium * (1 - self.limits.premium_sl_pct / 100.0))
        risk = premium - sl_prem
        tp_prem = _round_tick(premium + risk * self.limits.rr_target)
        order_tag = "SCAL" + pd.Timestamp.now().strftime("%H%M%S")

        if self.dry_run:
            self._log({**base, "qty": qty, "premium": premium, "stop_loss_premium": sl_prem,
                       "take_profit_premium": tp_prem, "status": "DRY_RUN",
                       "message": "would place market BUY with TPSL"})
            return None

        try:
            response = self.broker.place_option_buy(
                symbol, qty,
                product_type=self.limits.product_type,
                order_tag=order_tag,
                stop_loss=sl_prem,
                take_profit=tp_prem,
            )
            order_id = (response or {}).get("id", "")
            self.state["trades"] = int(self.state.get("trades", 0)) + 1
            self.state["open"] = {"symbol": symbol, "order_id": order_id, "qty": qty,
                                  "premium": premium, "time": base["logged_at"],
                                  "direction": direction}
            self._save_state()
            self._log({**base, "qty": qty, "premium": premium, "stop_loss_premium": sl_prem,
                       "take_profit_premium": tp_prem, "order_id": order_id, "status": "PLACED",
                       "message": str((response or {}).get("message", ""))})
            print(f"[ORDER] {instrument} {direction} {symbol} qty={qty} @ ~{premium:.2f} "
                  f"SL={sl_prem:.2f} TP={tp_prem:.2f} id={order_id}")
            return response
        except Exception as exc:
            self._log({**base, "qty": qty, "premium": premium, "stop_loss_premium": sl_prem,
                       "take_profit_premium": tp_prem, "status": "ERROR", "message": str(exc)})
            print(f"[ORDER] failed {instrument} {direction}: {exc}")
            return None


def run_live_orders(client, instruments: list[dict], entry_minutes: int, strategy_cfg: dict,
                    limits: OrderLimits, iterations: int = 1, poll_seconds: int = 60,
                    lookback_days: int = 5, yes: bool = False, out_dir: Path | None = None,
                    dry_run: bool = False) -> None:
    """Poll Fyers candles and place REAL orders on fresh signals (gated)."""
    from fyers_client import FyersClientError

    out_dir = Path(out_dir or Path(__file__).resolve().parent / "outputs")
    executor = RealOrderExecutor(
        client, limits,
        state_path=out_dir / "orders_state.json",
        log_path=out_dir / "orders_log.csv",
        dry_run=dry_run,
    )
    print("=" * 70)
    print("REAL ORDER MODE" + (" (dry run - no orders will be sent)" if dry_run else ""))
    print(f"lots={limits.lots} product={limits.product_type} max_trades/day={limits.max_trades_per_day} "
          f"max_premium=Rs{limits.max_premium_inr:.0f} AI>= {limits.min_ai_prob:.2f}")
    print(f"instruments={[i['name'] for i in instruments]} TF={entry_minutes}m")
    print("=" * 70)
    if not dry_run and not yes:
        answer = input("Type YES to place REAL orders with real money: ").strip()
        if answer != "YES":
            print("Aborted - no orders placed.")
            return

    bias_candidates = [5, 15, 30, 60]
    count = 0
    while iterations == 0 or count < iterations:
        count += 1
        to_date = pd.Timestamp.today().date()
        from_date = (pd.Timestamp.today() - pd.Timedelta(days=int(lookback_days))).date()
        for inst in instruments:
            try:
                candles = client.get_candles(inst["fyers_symbol"], str(entry_minutes),
                                             str(from_date), str(to_date))
                if len(candles) < 60:
                    print(f"  ! {inst['name']}: only {len(candles)} candles, skip")
                    continue
                bias_tf = next_higher_bias(int(entry_minutes), bias_candidates)
                analysis, signals, _, _ = analyse_candles(
                    candles, inst, strategy_cfg, int(entry_minutes), int(bias_tf)
                )
                if len(signals) == 0:
                    continue
                last_bar = analysis["timestamp"].iloc[-1]
                fresh = signals[signals["timestamp"] == last_bar]
                if len(fresh) == 0:
                    continue  # only act on the newest closed candle
                signals_ai, _metrics, _model = train_and_score(
                    analysis, signals, int(entry_minutes),
                    horizon_minutes=int(strategy_cfg.get("horizon_minutes", 30)),
                    sl_atr_mult=float(strategy_cfg.get("sl_atr_mult", 0.9)),
                    rr=float(strategy_cfg.get("rr_target", 1.5)),
                )
                fresh = signals_ai[signals_ai["timestamp"] == last_bar]
                if len(fresh) == 0:
                    continue
                sig = fresh.iloc[-1]
                chain = client.get_option_chain(inst["fyers_symbol"], strike_count=3)
                option_info = client.parse_atm(chain)
                executor.maybe_enter(
                    sig, option_info, lot_size=inst.get("lot_size"),
                    ai_prob=sig.get("ai_target_prob"),
                )
            except FyersClientError as exc:
                print(f"  ! {inst.get('name')}: {exc}")
            except Exception as exc:  # keep the loop alive
                print(f"  ! {inst.get('name')} poll failed: {exc}")
        if iterations == 0 or count < iterations:
            time.sleep(poll_seconds)
    print(f"Order log: {executor.log_path}")
