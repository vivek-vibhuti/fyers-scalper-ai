"""Spot-proxy backtest of CE/PE signals.

IMPORTANT: this evaluates movement of the underlying index/stock spot
(in points), NOT actual option premium P&L. Real premium P&L also
depends on theta decay, IV change, delta, spread and charges.
Use it to compare filters/combinations, then paper-trade on premiums.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def evaluate_signals(df: pd.DataFrame, signals: pd.DataFrame, entry_minutes: int, horizon_minutes: int = 30):
    cols = [
        "timestamp", "instrument", "timeframe_minutes", "direction", "spot",
        "outcome", "points", "exit_time", "exit_price",
    ]
    if signals is None or len(signals) == 0 or len(df) == 0:
        summary = {
            "trades": 0, "target_hits": 0, "sl_hits": 0, "timeouts": 0,
            "target_rate_pct": 0.0, "positive_rate_pct": 0.0,
            "expectancy_points": 0.0, "total_points": 0.0,
            "profit_factor": 0.0, "max_drawdown_points": 0.0,
        }
        return pd.DataFrame(columns=cols), summary

    horizon_bars = max(1, int(round(horizon_minutes / max(1, entry_minutes))))
    pos = {ts: i for i, ts in enumerate(df["timestamp"])}
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    times = list(df["timestamp"])

    rows = []
    for _, s in signals.iterrows():
        ts = s["timestamp"]
        if ts not in pos:
            continue
        i = pos[ts]
        spot = float(s["spot"])
        sl_pts = float(s["sl_spot_points"])
        tp_pts = float(s["target_spot_points"])
        direction = s["direction"]
        outcome = "TIMEOUT"
        points = None
        exit_idx = i
        # scan forward, same trading day only; SL assumed first if both hit in one bar
        end = min(len(df) - 1, i + horizon_bars)
        for j in range(i + 1, end + 1):
            if times[j].date() != times[i].date():
                break
            exit_idx = j
            if direction == "CE":
                hit_sl = low[j] <= spot - sl_pts
                hit_tp = high[j] >= spot + tp_pts
            else:
                hit_sl = high[j] >= spot + sl_pts
                hit_tp = low[j] <= spot - tp_pts
            if hit_sl:
                outcome, points = "SL", -sl_pts
                break
            if hit_tp:
                outcome, points = "TARGET", tp_pts
                break
        if points is None:
            exit_price = float(close[exit_idx])
            points = (exit_price - spot) if direction == "CE" else (spot - exit_price)
        exit_price = float(
            spot - sl_pts if outcome == "SL" and direction == "CE"
            else spot + sl_pts if outcome == "SL"
            else spot + tp_pts if outcome == "TARGET" and direction == "CE"
            else spot - tp_pts if outcome == "TARGET"
            else close[exit_idx]
        )
        rows.append(
            {
                "timestamp": ts,
                "instrument": s["instrument"],
                "timeframe_minutes": int(s["timeframe_minutes"]),
                "direction": direction,
                "spot": spot,
                "outcome": outcome,
                "points": float(points),
                "exit_time": times[exit_idx],
                "exit_price": exit_price,
            }
        )

    results = pd.DataFrame(rows, columns=cols)
    if len(results) == 0:
        summary = {
            "trades": 0, "target_hits": 0, "sl_hits": 0, "timeouts": 0,
            "target_rate_pct": 0.0, "positive_rate_pct": 0.0,
            "expectancy_points": 0.0, "total_points": 0.0,
            "profit_factor": 0.0, "max_drawdown_points": 0.0,
        }
        return results, summary

    pts = results["points"].to_numpy(dtype=float)
    gross_win = pts[pts > 0].sum()
    gross_loss = -pts[pts < 0].sum()
    cum = np.cumsum(pts)
    peak = np.maximum.accumulate(np.insert(cum, 0, 0.0))
    dd = peak[1:] - cum
    summary = {
        "trades": int(len(results)),
        "target_hits": int((results["outcome"] == "TARGET").sum()),
        "sl_hits": int((results["outcome"] == "SL").sum()),
        "timeouts": int((results["outcome"] == "TIMEOUT").sum()),
        "target_rate_pct": round(float((results["outcome"] == "TARGET").mean() * 100), 2),
        "positive_rate_pct": round(float((pts > 0).mean() * 100), 2),
        "expectancy_points": round(float(pts.mean()), 2),
        "total_points": round(float(pts.sum()), 2),
        "profit_factor": round(float(gross_win / gross_loss), 3) if gross_loss > 0 else None,
        "max_drawdown_points": round(float(dd.max()) if len(dd) else 0.0, 2),
    }
    return results, summary
