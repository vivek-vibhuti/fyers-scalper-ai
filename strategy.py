"""SMA + ICT scoring engine.

For every closed candle it computes a bull score and a bear score (0-100):
  trend (SMA/VWAP)        20
  market structure / BOS   20
  FVG / Order-Block tap    25
  liquidity sweep          15
  RSI momentum             10
  premium/discount zone    10
A CE/PE alert is emitted only if the winning score >= threshold,
beats the opposite score by the gap, is inside a kill-zone, is not
blocked by the higher-timeframe bias, and the cooldown has passed.
No future data is used: a swing pivot is only usable `swing_right`
bars after it occurred, and the bias timeframe uses completed bars only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from demo_data import resample_candles
from ict import is_in_kill_zone
from indicators import add_indicators


def _bias_lean(df_raw: pd.DataFrame, entry_minutes: int, bias_minutes: int, cfg: dict) -> np.ndarray:
    """+1 bullish / -1 bearish / 0 neutral from the higher timeframe, completed bars only."""
    if bias_minutes > entry_minutes:
        bias_df = resample_candles(df_raw, bias_minutes)
    else:
        bias_df = df_raw.copy()
    if len(bias_df) < 5:
        return np.zeros(len(df_raw), dtype=int)
    bias_df = add_indicators(
        bias_df,
        sma_periods=tuple(cfg.get("sma_periods", [9, 21, 50])),
        ema_periods=tuple(cfg.get("ema_periods", [9, 21])),
        rsi_period=int(cfg.get("rsi_period", 14)),
        atr_period=int(cfg.get("atr_period", 14)),
    )
    sma50 = bias_df.get("sma_50", bias_df.get("sma_21"))
    lean = np.zeros(len(bias_df), dtype=int)
    close = bias_df["close"].to_numpy(dtype=float)
    vwap = bias_df["vwap"].to_numpy(dtype=float)
    ref = sma50.to_numpy(dtype=float) if sma50 is not None else np.full(len(bias_df), np.nan)
    for i in range(len(bias_df)):
        if np.isnan(ref[i]) and np.isnan(vwap[i]):
            continue
        bull = (not np.isnan(ref[i]) and close[i] > ref[i]) and (np.isnan(vwap[i]) or close[i] > vwap[i])
        bear = (not np.isnan(ref[i]) and close[i] < ref[i]) and (np.isnan(vwap[i]) or close[i] < vwap[i])
        if bull and not bear:
            lean[i] = 1
        elif bear and not bull:
            lean[i] = -1
    bias_df = bias_df.assign(
        effective_time=bias_df["timestamp"] + pd.Timedelta(minutes=int(bias_minutes)),
        bias_lean=lean,
    )
    merged = pd.merge_asof(
        pd.DataFrame({"timestamp": df_raw["timestamp"]}).sort_values("timestamp"),
        bias_df[["effective_time", "bias_lean"]].sort_values("effective_time"),
        left_on="timestamp",
        right_on="effective_time",
        direction="backward",
    )
    return merged["bias_lean"].fillna(0).to_numpy(dtype=int)


def analyse_candles(
    df_raw: pd.DataFrame,
    instrument: dict,
    strategy_cfg: dict,
    entry_minutes: int,
    bias_minutes: int,
):
    """Return (analysis_df, signals_df, fvg_zones, order_blocks)."""
    cfg = strategy_cfg
    sma_periods = sorted(set(list(cfg.get("sma_periods", [9, 21, 50])) + [9, 21, 50]))
    df = add_indicators(
        df_raw,
        sma_periods=tuple(sma_periods),
        ema_periods=tuple(cfg.get("ema_periods", [9, 21])),
        rsi_period=int(cfg.get("rsi_period", 14)),
        atr_period=int(cfg.get("atr_period", 14)),
    )
    bias_lean = _bias_lean(df_raw, entry_minutes, bias_minutes, cfg)

    n = len(df)
    o = df["open"].to_numpy(dtype=float)
    h = df["high"].to_numpy(dtype=float)
    l = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    sma9 = df["sma_9"].to_numpy(dtype=float)
    sma21 = df["sma_21"].to_numpy(dtype=float)
    sma50 = df["sma_50"].to_numpy(dtype=float)
    vwap = df["vwap"].to_numpy(dtype=float)
    rsi = df["rsi"].to_numpy(dtype=float)
    atr = df["atr"].to_numpy(dtype=float)
    times = list(df["timestamp"])

    left = int(cfg.get("swing_left", 2))
    right = int(cfg.get("swing_right", 2))
    threshold = float(cfg.get("signal_threshold", 70))
    gap_needed = float(cfg.get("min_score_gap", 15))
    cooldown = int(cfg.get("cooldown_bars", 3))

    bull_scores = np.zeros(n)
    bear_scores = np.zeros(n)
    signal_dir = np.array([""] * n, dtype=object)
    swing_high_event = np.full(n, np.nan)
    swing_low_event = np.full(n, np.nan)
    bos_up_arr = np.zeros(n, dtype=bool)
    bos_down_arr = np.zeros(n, dtype=bool)
    sweep_high_arr = np.zeros(n, dtype=bool)
    sweep_low_arr = np.zeros(n, dtype=bool)
    # --- SMC A-to-Z additions (Lectures 3,6,7,8,10): IDM, ITH/ITL, OTE ---
    sweep_idm_high_arr = np.zeros(n, dtype=bool)
    sweep_idm_low_arr = np.zeros(n, dtype=bool)
    idm_high_arr = np.full(n, np.nan)
    idm_low_arr = np.full(n, np.nan)
    ith_arr = np.full(n, np.nan)
    itl_arr = np.full(n, np.nan)
    ote_bull_arr = np.zeros(n, dtype=bool)
    ote_bear_arr = np.zeros(n, dtype=bool)
    ote_retrace_arr = np.full(n, 0.5)

    last_sh = np.nan
    prev_sh = np.nan
    last_sl = np.nan
    prev_sl = np.nan
    last_bos_up = -10**9
    last_bos_down = -10**9
    last_sweep_low = -10**9
    last_sweep_high = -10**9
    last_signal_idx = -10**9

    idm_high = np.nan
    idm_low = np.nan
    last_ith = np.nan
    last_itl = np.nan
    ote_leg = None  # (direction, leg_low, leg_high, start_idx) from latest BOS

    fvgs: list[dict] = []
    order_blocks: list[dict] = []
    breaker_blocks: list[dict] = []
    active_fvgs: list[dict] = []
    active_obs: list[dict] = []
    active_breakers: list[dict] = []

    signals: list[dict] = []
    step = float(instrument.get("strike_step") or 0)
    rr = float(cfg.get("rr_target", 1.5))
    sl_mult = float(cfg.get("sl_atr_mult", 0.9))

    # cumulative intraday range for premium/discount
    day_high = np.nan
    day_low = np.nan
    current_day = None

    for i in range(n):
        if times[i].date() != current_day:
            current_day = times[i].date()
            day_high = h[i]
            day_low = l[i]
        else:
            day_high = max(day_high, h[i])
            day_low = min(day_low, l[i])

        # --- confirmed swing pivots (pivot bar = i-right, known only now) ---
        p = i - right
        if p >= left:
            win_h = h[p - left : p + right + 1]
            win_l = l[p - left : p + right + 1]
            if h[p] == win_h.max() and int(np.argmax(win_h)) == left:
                prev_sh = last_sh
                last_sh = h[p]
                swing_high_event[i] = h[p]
                # L3: IDM = first left swing before a confirmed higher high
                if not np.isnan(prev_sh) and last_sh > prev_sh:
                    idm_high = prev_sh
            if l[p] == win_l.min() and int(np.argmin(win_l)) == left:
                prev_sl = last_sl
                last_sl = l[p]
                swing_low_event[i] = l[p]
                if not np.isnan(prev_sl) and last_sl < prev_sl:
                    idm_low = prev_sl

        # L8: intermediate-term swings (5-bar pivots -> ITH/ITL)
        p5 = i - 5
        if p5 >= 5:
            win_h5 = h[p5 - 5 : p5 + 6]
            win_l5 = l[p5 - 5 : p5 + 6]
            if h[p5] == win_h5.max() and int(np.argmax(win_h5)) == 5:
                last_ith = h[p5]
            if l[p5] == win_l5.min() and int(np.argmin(win_l5)) == 5:
                last_itl = l[p5]
        idm_high_arr[i] = idm_high
        idm_low_arr[i] = idm_low
        ith_arr[i] = last_ith
        itl_arr[i] = last_itl

        trend_up = (
            not np.isnan(last_sh) and not np.isnan(prev_sh)
            and not np.isnan(last_sl) and not np.isnan(prev_sl)
            and last_sh > prev_sh and last_sl > prev_sl
        )
        trend_down = (
            not np.isnan(last_sh) and not np.isnan(prev_sh)
            and not np.isnan(last_sl) and not np.isnan(prev_sl)
            and last_sh < prev_sh and last_sl < prev_sl
        )

        # --- BOS + order block creation ---
        if i >= 1 and not np.isnan(last_sh) and c[i] > last_sh >= c[i - 1]:
            bos_up_arr[i] = True
            last_bos_up = i
            ote_leg = ("up", float(last_sl) if not np.isnan(last_sl) else float(l[i]),
                       float(np.max(h[max(0, i - 20) : i + 1])), i)
            for j in range(i - 1, max(-1, i - 16), -1):
                if c[j] < o[j]:  # last bearish candle = bullish order block
                    z_top, z_bot = float(h[j]), float(l[j])
                    # L4: inside-bar OB expands to the mother candle range
                    if j >= 1 and h[j] <= h[j - 1] and l[j] >= l[j - 1]:
                        z_top, z_bot = float(h[j - 1]), float(l[j - 1])
                    zone = {
                        "type": "bullish", "created_idx": j, "created_time": times[j],
                        "top": z_top, "bottom": z_bot,
                        "mitigated_idx": None, "mitigated_time": None, "bos_idx": i,
                    }
                    order_blocks.append(zone)
                    # L4 rule: OB is valid/active only with an FVG beyond it
                    _has_fvg = any(z["type"] == "bullish" and z["bottom"] >= z_top - 1e-9 for z in fvgs)
                    _has_fvg = _has_fvg or (i >= 2 and l[i] > h[i - 2] and h[i - 2] >= z_top)
                    if _has_fvg:
                        active_obs.append(zone)
                    break
        if i >= 1 and not np.isnan(last_sl) and c[i] < last_sl <= c[i - 1]:
            bos_down_arr[i] = True
            last_bos_down = i
            ote_leg = ("down", float(np.min(l[max(0, i - 20) : i + 1])),
                       float(last_sh) if not np.isnan(last_sh) else float(h[i]), i)
            for j in range(i - 1, max(-1, i - 16), -1):
                if c[j] > o[j]:
                    z_top, z_bot = float(h[j]), float(l[j])
                    if j >= 1 and h[j] <= h[j - 1] and l[j] >= l[j - 1]:
                        z_top, z_bot = float(h[j - 1]), float(l[j - 1])
                    zone = {
                        "type": "bearish", "created_idx": j, "created_time": times[j],
                        "top": z_top, "bottom": z_bot,
                        "mitigated_idx": None, "mitigated_time": None, "bos_idx": i,
                    }
                    order_blocks.append(zone)
                    _has_fvg = any(z["type"] == "bearish" and z["top"] <= z_bot + 1e-9 for z in fvgs)
                    _has_fvg = _has_fvg or (i >= 2 and h[i] < l[i - 2] and l[i - 2] <= z_bot)
                    if _has_fvg:
                        active_obs.append(zone)
                    break

        # --- liquidity sweeps vs last confirmed swing ---
        if not np.isnan(last_sh) and h[i] > last_sh and c[i] < last_sh:
            sweep_high_arr[i] = True
            last_sweep_high = i
        if not np.isnan(last_sl) and l[i] < last_sl and c[i] > last_sl:
            sweep_low_arr[i] = True
            last_sweep_low = i
        # L6: IDM sweeps (wick beyond IDM, close back inside)
        if not np.isnan(idm_high) and h[i] > idm_high and c[i] < idm_high:
            sweep_idm_high_arr[i] = True
        if not np.isnan(idm_low) and l[i] < idm_low and c[i] > idm_low:
            sweep_idm_low_arr[i] = True

        # --- FVG creation at bar i ---
        if i >= 2:
            if l[i] > h[i - 2]:
                zone = {
                    "type": "bullish", "created_idx": i, "created_time": times[i],
                    "top": float(l[i]), "bottom": float(h[i - 2]),
                    "mitigated_idx": None, "mitigated_time": None,
                }
                fvgs.append(zone)
                # L4: FVG counts only in trend/BOS context (IDM-confirmed structure)
                if trend_up or (i - last_bos_up) <= 10:
                    active_fvgs.append(zone)
            elif h[i] < l[i - 2]:
                zone = {
                    "type": "bearish", "created_idx": i, "created_time": times[i],
                    "top": float(l[i - 2]), "bottom": float(h[i]),
                    "mitigated_idx": None, "mitigated_time": None,
                }
                fvgs.append(zone)
                if trend_down or (i - last_bos_down) <= 10:
                    active_fvgs.append(zone)

        # L10: OTE retracement of the latest BOS displacement leg (62-79% zone)
        if ote_leg is not None and i - ote_leg[3] <= 30:
            _dir, _leg_lo, _leg_hi, _leg_start = ote_leg
            _rng = _leg_hi - _leg_lo
            if _rng > 0:
                if _dir == "up":
                    _pos = (_leg_hi - c[i]) / _rng
                    ote_retrace_arr[i] = _pos
                    ote_bull_arr[i] = 0.62 <= _pos <= 0.79
                else:
                    _pos = (c[i] - _leg_lo) / _rng
                    ote_retrace_arr[i] = _pos
                    ote_bear_arr[i] = 0.62 <= _pos <= 0.79

        # --- zone tap / near / mitigation (only zones created before/at i) ---
        bull_tap = bear_tap = False
        bull_near = bear_near = False
        atr_i = atr[i] if not np.isnan(atr[i]) else 0.0
        for zones_list, is_ob in ((active_fvgs, False), (active_obs, True), (active_breakers, True)):
            for z in list(zones_list):
                if z["created_idx"] == i and (not is_ob or zones_list is active_breakers):
                    continue  # a gap/breaker cannot be tapped by its own creation bar
                top, bottom = z["top"], z["bottom"]
                in_zone = l[i] <= top and h[i] >= bottom
                if z["type"] == "bullish":
                    if in_zone and c[i] > o[i]:
                        bull_tap = True
                    dist = 0.0 if bottom <= c[i] <= top else min(abs(c[i] - top), abs(c[i] - bottom))
                    if atr_i > 0 and dist <= 0.15 * atr_i:
                        bull_near = True
                    if c[i] < bottom:  # fully through -> mitigated
                        z["mitigated_idx"] = i
                        z["mitigated_time"] = times[i]
                        zones_list.remove(z)
                        # L7: failed bullish OB flips into a bearish breaker block
                        if zones_list is active_obs:
                            _br = {
                                "type": "bearish", "created_idx": i, "created_time": times[i],
                                "top": top, "bottom": bottom,
                                "mitigated_idx": None, "mitigated_time": None, "bos_idx": z.get("bos_idx", i),
                            }
                            breaker_blocks.append(_br)
                            active_breakers.append(_br)
                else:
                    if in_zone and c[i] < o[i]:
                        bear_tap = True
                    dist = 0.0 if bottom <= c[i] <= top else min(abs(c[i] - top), abs(c[i] - bottom))
                    if atr_i > 0 and dist <= 0.15 * atr_i:
                        bear_near = True
                    if c[i] > top:
                        z["mitigated_idx"] = i
                        z["mitigated_time"] = times[i]
                        zones_list.remove(z)
                        # L7: failed bearish OB flips into a bullish breaker block
                        if zones_list is active_obs:
                            _br = {
                                "type": "bullish", "created_idx": i, "created_time": times[i],
                                "top": top, "bottom": bottom,
                                "mitigated_idx": None, "mitigated_time": None, "bos_idx": z.get("bos_idx", i),
                            }
                            breaker_blocks.append(_br)
                            active_breakers.append(_br)
        active_fvgs = active_fvgs[-80:]
        active_obs = active_obs[-40:]
        active_breakers = active_breakers[-40:]

        # --- scoring ---
        if np.isnan(sma50[i]):
            continue
        bull = bear = 0.0
        bull_reasons: list[str] = []
        bear_reasons: list[str] = []

        # trend (20)
        b_trend = 0.0
        if sma9[i] > sma21[i] > sma50[i]:
            b_trend += 10; bull_reasons.append("SMA 9>21>50")
        elif sma9[i] > sma21[i]:
            b_trend += 6
        if c[i] > sma50[i]:
            b_trend += 5
        if c[i] > vwap[i]:
            b_trend += 5; bull_reasons.append("above VWAP")
        bull += min(b_trend, 20.0)

        s_trend = 0.0
        if sma9[i] < sma21[i] < sma50[i]:
            s_trend += 10; bear_reasons.append("SMA 9<21<50")
        elif sma9[i] < sma21[i]:
            s_trend += 6
        if c[i] < sma50[i]:
            s_trend += 5
        if c[i] < vwap[i]:
            s_trend += 5; bear_reasons.append("below VWAP")
        bear += min(s_trend, 20.0)

        # structure (20)
        if i - last_bos_up <= 3:
            bull += 15; bull_reasons.append("BOS up")
        elif trend_up:
            bull += 8; bull_reasons.append("HH/HL structure")
        if i - last_bos_down <= 3:
            bear += 15; bear_reasons.append("BOS down")
        elif trend_down:
            bear += 8; bear_reasons.append("LH/LL structure")

        # ICT zone (25) — FVG-tap / breaker-tap / reclaim, else OTE zone, else near
        if bull_tap:
            bull += 25; bull_reasons.append("Bullish FVG/OB tap")
        elif ote_bull_arr[i]:
            bull += 15; bull_reasons.append("OTE 62-79% retracement")
        elif bull_near:
            bull += 12; bull_reasons.append("Near bullish FVG/OB")
        if bear_tap:
            bear += 25; bear_reasons.append("Bearish FVG/OB tap")
        elif ote_bear_arr[i]:
            bear += 15; bear_reasons.append("OTE 62-79% retracement")
        elif bear_near:
            bear += 12; bear_reasons.append("Near bearish FVG/OB")

        # liquidity (15)
        if i - last_sweep_low <= 3:
            bull += 15; bull_reasons.append("Liquidity sweep low + reclaim")
        if i - last_sweep_high <= 3:
            bear += 15; bear_reasons.append("Liquidity sweep high + reject")

        # momentum (10)
        if i >= 1 and not np.isnan(rsi[i]) and not np.isnan(rsi[i - 1]):
            if 52 <= rsi[i] <= 72 and rsi[i] >= rsi[i - 1]:
                bull += 10; bull_reasons.append("RSI momentum up")
            elif 50 <= rsi[i] < 52 and rsi[i] >= rsi[i - 1]:
                bull += 5
            if 28 <= rsi[i] <= 48 and rsi[i] <= rsi[i - 1]:
                bear += 10; bear_reasons.append("RSI momentum down")
            elif 48 < rsi[i] <= 50 and rsi[i] <= rsi[i - 1]:
                bear += 5

        # premium / discount of the day so far (10)
        day_range = day_high - day_low
        if day_range and day_range > 0:
            pos = (c[i] - day_low) / day_range
            if pos <= 0.40:
                bull += 10; bull_reasons.append("Discount zone")
            elif pos <= 0.50:
                bull += 5
            if pos >= 0.60:
                bear += 10; bear_reasons.append("Premium zone")
            elif pos >= 0.50:
                bear += 5

        bull_scores[i] = bull
        bear_scores[i] = bear

        # --- signal gate ---
        if not is_in_kill_zone(times[i], cfg.get("kill_zones", [])):
            continue
        no_entry_after = cfg.get("no_entry_after")
        if no_entry_after and times[i].time() >= pd.Timestamp(f"2000-01-01 {no_entry_after}").time():
            continue
        if i - last_signal_idx < cooldown:
            continue

        direction = None
        reasons: list[str] = []
        if bull >= threshold and (bull - bear) >= gap_needed and bias_lean[i] >= 0:
            direction = "CE"
            reasons = bull_reasons
        elif bear >= threshold and (bear - bull) >= gap_needed and bias_lean[i] <= 0:
            direction = "PE"
            reasons = bear_reasons
        if direction is None:
            continue

        sl_pts = float(sl_mult * atr_i) if atr_i > 0 else float(c[i] * 0.001)
        sl_pts = max(round(sl_pts, 2), 0.5)
        tp_pts = round(sl_pts * rr, 2)
        atm = int(round(c[i] / step) * step) if step and step > 0 else float(c[i])
        signal_dir[i] = direction
        last_signal_idx = i
        signals.append(
            {
                "timestamp": times[i],
                "instrument": instrument.get("name", ""),
                "timeframe_minutes": int(entry_minutes),
                "bias_timeframe_minutes": int(bias_minutes),
                "direction": direction,
                "spot": float(c[i]),
                "atm_strike": atm,
                "bull_score": float(bull),
                "bear_score": float(bear),
                "sl_spot_points": sl_pts,
                "target_spot_points": tp_pts,
                "sl_spot_price": float(c[i] - sl_pts if direction == "CE" else c[i] + sl_pts),
                "target_spot_price": float(c[i] + tp_pts if direction == "CE" else c[i] - tp_pts),
                "premium_sl_pct_suggestion": float(cfg.get("premium_sl_pct", 35)),
                "reasons": "; ".join(reasons),
            }
        )

    df = df.assign(
        bull_score=bull_scores,
        bear_score=bear_scores,
        bias_lean=bias_lean,
        signal=signal_dir,
        swing_high_event=swing_high_event,
        swing_low_event=swing_low_event,
        bos_up=bos_up_arr,
        bos_down=bos_down_arr,
        sweep_high=sweep_high_arr,
        sweep_low=sweep_low_arr,
        sweep_idm_high=sweep_idm_high_arr,
        sweep_idm_low=sweep_idm_low_arr,
        idm_high=idm_high_arr,
        idm_low=idm_low_arr,
        ith=ith_arr,
        itl=itl_arr,
        ote_bull=ote_bull_arr,
        ote_bear=ote_bear_arr,
        ote_retrace_pos=ote_retrace_arr,
        last_swing_high=last_sh,
    )
    signal_cols = [
        "timestamp", "instrument", "timeframe_minutes", "bias_timeframe_minutes",
        "direction", "spot", "atm_strike", "bull_score", "bear_score",
        "sl_spot_points", "target_spot_points", "sl_spot_price",
        "target_spot_price", "premium_sl_pct_suggestion", "reasons",
    ]
    signals_df = pd.DataFrame(signals, columns=signal_cols)
    return df, signals_df, fvgs, order_blocks
