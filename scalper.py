"""Fully Scalper AI — paper execution engine + live polling loop.

PaperScalper processes signals one position at a time (no overlapping
trades): entry at signal spot, exit on SL / Target / trailing-stop /
time-horizon. Trailing activates only from the *next* bar (conservative,
no intrabar lookahead).

Live loop (v1): polls Fyers candles, re-runs analysis on the fetched
window, runs the paper scalper, and emits trades that exited since the
last poll. Real orders are NOT placed (see FyersClient.place_option_buy).
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from ai_model import train_and_score


class PaperScalper:
    def __init__(self, entry_minutes: int, horizon_minutes: int = 30,
                 min_ai_prob: float | None = None, cost_fraction_of_sl: float = 0.0):
        self.entry_minutes = int(entry_minutes)
        self.horizon_minutes = int(horizon_minutes)
        self.horizon_bars = max(1, int(round(horizon_minutes / max(1, entry_minutes))))
        self.min_ai_prob = min_ai_prob
        self.cost_fraction_of_sl = float(cost_fraction_of_sl or 0.0)

    def run(self, df: pd.DataFrame, signals: pd.DataFrame):
        cols = [
            "timestamp", "instrument", "timeframe_minutes", "direction", "entry_spot",
            "atm_strike", "exit_time", "exit_price", "outcome", "points",
            "ai_target_prob", "bull_score", "bear_score",
        ]
        if signals is None or len(signals) == 0 or len(df) == 0:
            return pd.DataFrame(columns=cols), {"trades": 0, "expectancy_points": 0.0, "total_points": 0.0}
        pos = {ts: i for i, ts in enumerate(df["timestamp"])}
        high = df["high"].to_numpy(dtype=float)
        low = df["low"].to_numpy(dtype=float)
        close = df["close"].to_numpy(dtype=float)
        times = list(df["timestamp"])
        trades = []
        busy_until_idx = -1

        for _, s in signals.sort_values("timestamp").iterrows():
            ts = s["timestamp"]
            if ts not in pos:
                continue
            i = pos[ts]
            if i <= busy_until_idx:
                continue  # one position at a time
            entry = float(s["spot"])
            sl_pts = float(s["sl_spot_points"])
            tp_pts = float(s["target_spot_points"])
            # AI meta-filter: calibrated P(target) + expected value after costs.
            # Signals without a model probability (warm-up) are allowed through.
            if self.min_ai_prob is not None:
                _prob = s.get("ai_target_prob", np.nan)
                if pd.notna(_prob):
                    _ev = float(_prob) * tp_pts - (1 - float(_prob)) * sl_pts - self.cost_fraction_of_sl * sl_pts
                    if float(_prob) < float(self.min_ai_prob) or _ev <= 0:
                        continue
            direction = s["direction"]
            sl_price = entry - sl_pts if direction == "CE" else entry + sl_pts
            tp_price = entry + tp_pts if direction == "CE" else entry - tp_pts
            outcome, exit_price, exit_idx = "TIMEOUT", float(close[i]), i
            pending_trail = False
            for j in range(i + 1, min(len(df), i + self.horizon_bars + 1)):
                if times[j].date() != times[i].date():
                    break
                exit_idx = j
                if pending_trail:  # activate trail armed on a previous bar
                    protect = 0.2 * sl_pts
                    if direction == "CE":
                        sl_price = max(sl_price, entry + protect)
                    else:
                        sl_price = min(sl_price, entry - protect)
                    pending_trail = False
                if direction == "CE":
                    if low[j] <= sl_price:
                        outcome, exit_price = "SL", float(sl_price)
                        break
                    if high[j] >= tp_price:
                        outcome, exit_price = "TARGET", float(tp_price)
                        break
                    if high[j] >= entry + 0.6 * tp_pts:
                        pending_trail = True
                    exit_price = float(close[j])
                else:
                    if high[j] >= sl_price:
                        outcome, exit_price = "SL", float(sl_price)
                        break
                    if low[j] <= tp_price:
                        outcome, exit_price = "TARGET", float(tp_price)
                        break
                    if low[j] <= entry - 0.6 * tp_pts:
                        pending_trail = True
                    exit_price = float(close[j])
            else:
                exit_idx = min(i + self.horizon_bars, len(df) - 1)
                if times[exit_idx].date() == times[i].date():
                    exit_price = float(close[exit_idx])

            points = (exit_price - entry) if direction == "CE" else (entry - exit_price)
            busy_until_idx = exit_idx
            trades.append(
                {
                    "timestamp": ts,
                    "instrument": s.get("instrument", ""),
                    "timeframe_minutes": int(s.get("timeframe_minutes", self.entry_minutes)),
                    "direction": direction,
                    "entry_spot": entry,
                    "atm_strike": s.get("atm_strike"),
                    "exit_time": times[exit_idx],
                    "exit_price": float(exit_price),
                    "outcome": outcome,
                    "points": float(points),
                    "ai_target_prob": s.get("ai_target_prob", np.nan),
                    "bull_score": s.get("bull_score"),
                    "bear_score": s.get("bear_score"),
                }
            )
        out = pd.DataFrame(trades, columns=cols)
        if len(out) == 0:
            return out, {"trades": 0, "expectancy_points": 0.0, "total_points": 0.0,
                         "target_rate_pct": 0.0, "max_drawdown_points": 0.0}
        pts = out["points"].to_numpy(dtype=float)
        cum = np.cumsum(pts)
        peak = np.maximum.accumulate(np.insert(cum, 0, 0.0))
        summary = {
            "trades": int(len(out)),
            "target_hits": int((out["outcome"] == "TARGET").sum()),
            "target_rate_pct": round(float((out["outcome"] == "TARGET").mean() * 100), 2),
            "positive_rate_pct": round(float((pts > 0).mean() * 100), 2),
            "expectancy_points": round(float(pts.mean()), 2),
            "total_points": round(float(pts.sum()), 2),
            "max_drawdown_points": round(float((peak[1:] - cum).max()), 2),
        }
        return out, summary


def run_live_scalper_poll(client, instruments, entry_minutes, strategy_cfg,
                          horizon_minutes=30, iterations=1, poll_seconds=60,
                          lookback_days=5, on_update=None):
    """Polling paper-scalper loop. iterations=0 means run forever (Ctrl+C to stop).

    Each poll: fetch candles -> analyse -> AI/paper scalper -> emit paper
    trades that exited since the previous poll. Real orders never placed.
    """
    from strategy import analyse_candles

    emitted: list[pd.DataFrame] = []
    last_emit_time = {}
    count = 0
    while iterations == 0 or count < iterations:
        count += 1
        to_date = pd.Timestamp.today().date()
        from_date = (pd.Timestamp.today() - pd.Timedelta(days=int(lookback_days))).date()
        for inst in instruments:
            try:
                candles = client.get_candles(
                    inst["fyers_symbol"], str(entry_minutes), str(from_date), str(to_date)
                )
                if len(candles) < 60:
                    continue
                analysis, signals, _, _ = analyse_candles(
                    candles, inst, strategy_cfg, int(entry_minutes), int(entry_minutes)
                )
                try:
                    signals, _ai_metrics, _model = train_and_score(
                        analysis, signals, int(entry_minutes),
                        horizon_minutes=horizon_minutes,
                        sl_atr_mult=float(strategy_cfg.get("sl_atr_mult", 0.9)),
                        rr=float(strategy_cfg.get("rr_target", 1.5)),
                    )
                except Exception as ai_exc:
                    print(f"[scalper] AI scoring failed for {inst.get('name')}: {ai_exc}")
                _cost_frac = float(strategy_cfg.get("cost_atr_fraction", 0.15)) / float(strategy_cfg.get("sl_atr_mult", 0.9))
                trades, summary = PaperScalper(
                    entry_minutes, horizon_minutes,
                    min_ai_prob=float(strategy_cfg.get("ai_prob_threshold", 0.55)),
                    cost_fraction_of_sl=_cost_frac,
                ).run(analysis, signals)
            except Exception as exc:  # keep the loop alive on a bad poll/instrument
                print(f"[scalper] {inst.get('name')} poll failed: {exc}")
                continue
            fresh = trades[trades["exit_time"] > last_emit_time.get(inst["name"], pd.Timestamp.min)] \
                if len(trades) else trades
            if len(fresh):
                emitted.append(fresh)
                last_emit_time[inst["name"]] = fresh["exit_time"].max()
                msg = f"[paper] {inst['name']} {len(fresh)} trade(s) closed, expectancy={summary['expectancy_points']} pts"
                print(msg)
                if on_update:
                    on_update(fresh, summary)
        if iterations == 0 or count < iterations:
            time.sleep(poll_seconds)
    return pd.concat(emitted, ignore_index=True) if emitted else pd.DataFrame()
