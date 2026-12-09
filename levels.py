"""AI-drawn levels: Support/Resistance zones, PDH/PDL, Day Open, ORB,
VWAP bands, Equilibrium, Equal Highs/Lows (liquidity), nearest strikes.

Zones are built from swing pivots that were confirmed in the past.
These levels are for drawing/context; the core signal score is unchanged.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _cluster_points(points: list[dict], tol: float) -> list[list[dict]]:
    """Group pivot points whose prices are within `tol` of the group mean."""
    if not points:
        return []
    pts = sorted(points, key=lambda p: p["price"])
    groups: list[list[dict]] = [[pts[0]]]
    for p in pts[1:]:
        mean = float(np.mean([x["price"] for x in groups[-1]]))
        if abs(p["price"] - mean) <= tol:
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups


def compute_levels(df: pd.DataFrame, strike_step: float | None = None):
    """Return (levels_list, summary_dict).

    Each level: kind, label, level_type (support/resistance/neutral),
    price (mid), top, bottom, x0, x1, touches.
    """
    if df is None or len(df) == 0:
        return [], {"current_price": None, "nearest_support": None, "nearest_resistance": None}
    work = df.sort_values("timestamp").reset_index(drop=True)
    current = float(work["close"].iloc[-1])
    last_time = work["timestamp"].iloc[-1]
    atr_ref = float(work["atr"].median()) if "atr" in work and work["atr"].notna().any() else current * 0.001
    if not np.isfinite(atr_ref) or atr_ref <= 0:
        atr_ref = current * 0.001

    levels: list[dict] = []

    def add(kind, label, level_type, price, x0, x1, touches=1, top=None, bottom=None):
        top = float(price if top is None else top)
        bottom = float(price if bottom is None else bottom)
        levels.append(
            {
                "kind": kind, "label": label, "level_type": level_type,
                "price": float(price), "top": top, "bottom": bottom,
                "x0": x0, "x1": x1, "touches": int(touches),
            }
        )

    # ---- daily levels: PDH/PDL, day open, ORB(15m), VWAP bands, equilibrium ----
    days = list(work.groupby(work["timestamp"].dt.date))
    for idx, (day, day_df) in enumerate(days):
        if len(day_df) == 0:
            continue
        x0, x1 = day_df["timestamp"].iloc[0], day_df["timestamp"].iloc[-1]
        if idx > 0:
            prev = days[idx - 1][1]
            add("prev_day_high", f"PDH {float(prev['high'].max()):.2f}", "resistance",
                float(prev["high"].max()), x0, x1)
            add("prev_day_low", f"PDL {float(prev['low'].min()):.2f}", "support",
                float(prev["low"].min()), x0, x1)
        day_open = float(day_df["open"].iloc[0])
        add("day_open", f"Day Open {day_open:.2f}", "neutral", day_open, x0, x1)
        orb_end = x0 + pd.Timedelta(minutes=15)
        orb = day_df[day_df["timestamp"] < orb_end]
        if len(orb):
            add("orb_high", f"ORB High {float(orb['high'].max()):.2f}", "resistance",
                float(orb["high"].max()), x0, x1)
            add("orb_low", f"ORB Low {float(orb['low'].min()):.2f}", "support",
                float(orb["low"].min()), x0, x1)
        if day == days[-1][0]:
            equilibrium = (float(day_df["high"].max()) + float(day_df["low"].min())) / 2.0
            add("equilibrium", f"Equilibrium {equilibrium:.2f}", "neutral", equilibrium, x0, x1)
            if "vwap" in day_df and day_df["vwap"].notna().any():
                typical = (day_df["high"] + day_df["low"] + day_df["close"]) / 3.0
                vol = day_df["volume"].astype(float).where(day_df["volume"].astype(float) > 0, 1.0)
                mean = day_df["vwap"]
                var = (((typical - mean) ** 2) * vol).cumsum() / vol.cumsum()
                std = np.sqrt(var.clip(lower=0))
                add("vwap_band_high", f"VWAP +1SD {float(mean.iloc[-1] + std.iloc[-1]):.2f}",
                    "resistance", float(mean.iloc[-1] + std.iloc[-1]), x0, x1)
                add("vwap_band_low", f"VWAP -1SD {float(mean.iloc[-1] - std.iloc[-1]):.2f}",
                    "support", float(mean.iloc[-1] - std.iloc[-1]), x0, x1)

    # ---- Support/Resistance zones from confirmed swing pivots ----
    tol = max(0.15 * atr_ref, current * 0.0004)
    for col, side in (("swing_high_event", "highs"), ("swing_low_event", "lows")):
        if col not in work:
            from ict import add_swings

            tmp = add_swings(work)
            col = "swing_high_price" if side == "highs" else "swing_low_price"
            source = tmp[col]
        else:
            source = work[col]
        pts = [
            {"price": float(p), "time": t}
            for p, t in zip(source, work["timestamp"])
            if pd.notna(p)
        ]
        for group in _cluster_points(pts, tol):
            if len(group) < 2:
                continue
            prices = [g["price"] for g in group]
            top = max(prices) + 0.03 * atr_ref
            bottom = min(prices) - 0.03 * atr_ref
            mid = float(np.mean(prices))
            is_equal = (max(prices) - min(prices)) <= 0.30 * tol
            if side == "highs":
                label = (f"Equal Highs {mid:.2f}" if is_equal else f"Resistance {mid:.2f}")
                ltype = "resistance"
                kind = "equal_highs" if is_equal else "sr_zone"
            else:
                label = (f"Equal Lows {mid:.2f}" if is_equal else f"Support {mid:.2f}")
                ltype = "support"
                kind = "equal_lows" if is_equal else "sr_zone"
            levels.append(
                {
                    "kind": kind, "label": label, "level_type": ltype,
                    "price": mid, "top": float(top), "bottom": float(bottom),
                    "x0": group[0]["time"], "x1": last_time, "touches": len(group),
                }
            )

    # ---- nearby strike lines ----
    if strike_step and float(strike_step) > 0:
        step = float(strike_step)
        atm = round(current / step) * step
        for k in (-2, -1, 0, 1, 2):
            price = atm + k * step
            if price > 0:
                add("strike", f"Strike {price:.2f}", "neutral", float(price),
                    work["timestamp"].iloc[0], last_time)

    # ---- nearest support / resistance at the latest price ----
    above = [lv for lv in levels if lv["top"] > current]
    below = [lv for lv in levels if lv["bottom"] < current]
    nearest_resistance = min(above, key=lambda lv: lv["top"]) if above else None
    nearest_support = max(below, key=lambda lv: lv["bottom"]) if below else None
    summary = {
        "current_price": current,
        "atr_ref": atr_ref,
        "nearest_support": nearest_support,
        "nearest_resistance": nearest_resistance,
    }
    return levels, summary


def levels_for_chart(levels: list[dict], last_time) -> list[dict]:
    """Levels to draw: S/R zones (all) + only the latest day's daily levels.

    Drawing every day's PDH/ORB lines across a multi-day chart is clutter,
    so daily lines are shown for the last session; S/R zones stay full-width.
    """
    if not levels:
        return []
    last_day = pd.Timestamp(last_time).date()
    out = []
    for lv in levels:
        if lv["kind"] in ("sr_zone", "equal_highs", "equal_lows", "strike"):
            out.append(lv)
        elif pd.Timestamp(lv["x1"]).date() == last_day:
            out.append(lv)
    return out
