"""ICT building blocks: swings, Fair Value Gaps, kill-zones, bias timeframe."""
from __future__ import annotations

from datetime import time as dtime

import numpy as np
import pandas as pd


def parse_hhmm(value: str) -> dtime:
    hh, mm = value.strip().split(":")[:2]
    return dtime(int(hh), int(mm))


def is_in_kill_zone(ts: pd.Timestamp, zones) -> bool:
    t = ts.time()
    for z in zones or []:
        try:
            start_s, end_s = str(z).split("-")
            if parse_hhmm(start_s) <= t < parse_hhmm(end_s):
                return True
        except Exception:
            continue
    return False


def next_higher_bias(entry_minutes: int, candidates):
    higher = sorted(c for c in candidates if c > entry_minutes)
    return higher[0] if higher else entry_minutes


def add_swings(df: pd.DataFrame, left: int = 2, right: int = 2) -> pd.DataFrame:
    """Pivot highs/lows marked at the pivot bar (visualisation only).

    The strategy only *uses* a pivot after `right` more bars have closed,
    so backtests do not peek into the future.
    """
    out = df.copy()
    n = len(out)
    sh = np.full(n, np.nan)
    sl = np.full(n, np.nan)
    if n == 0:
        out["swing_high_price"] = sh
        out["swing_low_price"] = sl
        return out
    high = out["high"].astype(float).to_numpy()
    low = out["low"].astype(float).to_numpy()
    for i in range(left, n - right):
        window_h = high[i - left : i + right + 1]
        window_l = low[i - left : i + right + 1]
        # Strict pivot: highest on left, >= on right neighbours (ties go to first)
        if high[i] == window_h.max() and np.argmax(window_h) == left:
            sh[i] = high[i]
        if low[i] == window_l.min() and np.argmin(window_l) == left:
            sl[i] = low[i]
    out["swing_high_price"] = sh
    out["swing_low_price"] = sl
    return out


def detect_fvgs(df: pd.DataFrame) -> list[dict]:
    """Standalone FVG detector (strategy builds these live, bar by bar)."""
    zones: list[dict] = []
    if len(df) < 3:
        return zones
    high = df["high"].astype(float).to_numpy()
    low = df["low"].astype(float).to_numpy()
    times = list(df["timestamp"])
    for i in range(2, len(df)):
        if low[i] > high[i - 2]:
            zones.append(
                {
                    "type": "bullish",
                    "created_idx": i,
                    "created_time": times[i],
                    "top": float(low[i]),
                    "bottom": float(high[i - 2]),
                    "mitigated_idx": None,
                    "mitigated_time": None,
                }
            )
        elif high[i] < low[i - 2]:
            zones.append(
                {
                    "type": "bearish",
                    "created_idx": i,
                    "created_time": times[i],
                    "top": float(low[i - 2]),
                    "bottom": float(high[i]),
                    "mitigated_idx": None,
                    "mitigated_time": None,
                }
            )
    return zones
