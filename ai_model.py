"""ML scalper brain v2 — walk-forward meta-labeling (see RESEARCH.md).

Base rule (strategy.py) decides direction; this model estimates
P(triple-barrier target hits before stop) — a meta-label filter.

Validation: expanding-window walk-forward folds with purged training
samples (labels overlapping the test fold are dropped, plus embargo).
Each fold model is probability-calibrated (isotonic) on a later slice
of its own training window. Probabilities attached to signals are
strictly out-of-fold. Fallback model: HistGradientBoosting if LightGBM
is unavailable.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import accuracy_score, roc_auc_score

from ict import is_in_kill_zone

# Keep in sync with config.yaml strategy.kill_zones (default India windows)
DEFAULT_KILL_ZONES = ["09:15-11:30", "13:30-15:30"]

FEATURES = [
    "ret_1_atr", "ret_3_atr", "ret_5_atr", "ret_15_atr",
    "dist_sma9_atr", "dist_sma21_atr", "dist_sma50_atr", "dist_vwap_atr",
    "sma9_21_gap_atr", "sma21_50_gap_atr",
    "rsi", "rsi_diff_5", "atr_pct",
    "body_atr", "range_atr", "upper_wick_atr", "lower_wick_atr",
    "bull_score", "bear_score", "score_diff",
    "bos_up", "bos_down", "sweep_high", "sweep_low",
    "bars_since_bos_up", "bars_since_bos_down",
    "bars_since_sweep_low", "bars_since_sweep_high",
    "dist_last_swing_high_atr", "dist_last_swing_low_atr",
    "day_range_pos", "streak", "realized_vol_atr",
    "dist_pdh_atr", "dist_pdl_atr", "dist_dayopen_atr",
    "dist_orb_high_atr", "dist_orb_low_atr",
    "atr_pctile_100", "sma50_slope_10_atr", "in_killzone",
    "bias_lean", "dist_idm_high_atr", "dist_idm_low_atr",
    "sweep_idm_high", "sweep_idm_low", "dist_ith_atr", "dist_itl_atr",
    "ote_bull", "ote_bear", "ote_retrace_pos",
    "prev_day_dir_atr", "dist_prev_day_open_atr",
    "volume_ratio", "minute_sin", "minute_cos",
]


def _bars_since(flags: pd.Series, cap: int = 100) -> np.ndarray:
    out = np.full(len(flags), cap, dtype=float)
    last = -10**9
    for i, v in enumerate(flags.to_numpy(dtype=bool)):
        if v:
            last = i
        if last >= 0:
            out[i] = min(i - last, cap)
    return out


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    work = df.reset_index(drop=True)
    c = work["close"].astype(float)
    o = work["open"].astype(float)
    h = work["high"].astype(float)
    lo = work["low"].astype(float)
    atr = work["atr"].astype(float).replace(0, np.nan)

    def div(s):
        return s / atr

    def col(name, default=0.0):
        return work[name] if name in work else pd.Series(default, index=work.index)

    last_sh = col("swing_high_event", np.nan).ffill().shift(1) if "swing_high_event" in work else pd.Series(np.nan, index=work.index)
    last_sl = col("swing_low_event", np.nan).ffill().shift(1) if "swing_low_event" in work else pd.Series(np.nan, index=work.index)
    minute_of_day = work["timestamp"].dt.hour * 60 + work["timestamp"].dt.minute
    vol = work["volume"].astype(float)
    vol_ratio = vol / vol.rolling(20).mean().replace(0, np.nan)

    # intraday causal levels: day range pos, day open, prev-day H/L, opening-range H/L
    day_pos = np.full(len(work), 0.5)
    day_open_arr = np.full(len(work), np.nan)
    pdh_arr = np.full(len(work), np.nan)
    pdl_arr = np.full(len(work), np.nan)
    orbh_arr = np.full(len(work), np.nan)
    orbl_arr = np.full(len(work), np.nan)
    cur_day, dhi, dlo = None, np.nan, np.nan
    prev_dhi = prev_dlo = np.nan
    day_open_val, orb_h, orb_l = np.nan, np.nan, np.nan
    prev_day_open_val, prev_day_close_val = np.nan, np.nan
    prev_open_arr = np.full(len(work), np.nan)
    prev_dir_arr = np.full(len(work), np.nan)
    day_start_ts, orb_done = None, False
    for i in range(len(work)):
        ts = work["timestamp"].iloc[i]
        d = ts.date()
        if d != cur_day:
            if cur_day is not None:
                prev_dhi, prev_dlo = dhi, dlo
                prev_day_open_val = day_open_val
                prev_day_close_val = c.iloc[i - 1]
            cur_day, dhi, dlo = d, h.iloc[i], lo.iloc[i]
            day_open_val, orb_h, orb_l = o.iloc[i], h.iloc[i], lo.iloc[i]
            day_start_ts, orb_done = ts, False
        else:
            dhi, dlo = max(dhi, h.iloc[i]), min(dlo, lo.iloc[i])
            if not orb_done:
                if ts < day_start_ts + pd.Timedelta(minutes=15):
                    orb_h, orb_l = max(orb_h, h.iloc[i]), min(orb_l, lo.iloc[i])
                else:
                    orb_done = True
        day_open_arr[i] = day_open_val
        pdh_arr[i], pdl_arr[i] = prev_dhi, prev_dlo
        orbh_arr[i], orbl_arr[i] = orb_h, orb_l
        prev_open_arr[i] = prev_day_open_val
        prev_dir_arr[i] = prev_day_close_val - prev_day_open_val
        rng = dhi - dlo
        if rng and rng > 0:
            day_pos[i] = (c.iloc[i] - dlo) / rng

    # consecutive same-direction closes (signed streak, capped)
    streak = np.zeros(len(work))
    run = 0
    prev_up = None
    closes = c.to_numpy()
    for i in range(1, len(work)):
        up = closes[i] > closes[i - 1]
        if prev_up is None or up == prev_up:
            run += 1 if up else -1
        else:
            run = 1 if up else -1
            prev_up = up
        streak[i] = np.clip(run, -10, 10)
        prev_up = up

    feats = pd.DataFrame(
        {
            "ret_1_atr": div(c.diff(1)),
            "ret_3_atr": div(c.diff(3)),
            "ret_5_atr": div(c.diff(5)),
            "ret_15_atr": div(c.diff(15)),
            "dist_sma9_atr": div(c - col("sma_9", np.nan)),
            "dist_sma21_atr": div(c - col("sma_21", np.nan)),
            "dist_sma50_atr": div(c - col("sma_50", np.nan)),
            "dist_vwap_atr": div(c - col("vwap", np.nan)),
            "sma9_21_gap_atr": div(col("sma_9", np.nan) - col("sma_21", np.nan)),
            "sma21_50_gap_atr": div(col("sma_21", np.nan) - col("sma_50", np.nan)),
            "rsi": col("rsi", np.nan),
            "rsi_diff_5": col("rsi", np.nan) - col("rsi", np.nan).shift(5) if "rsi" in work else np.nan,
            "atr_pct": atr / c * 100,
            "body_atr": div(c - o),
            "range_atr": div(h - lo),
            "upper_wick_atr": div(h - pd.concat([o, c], axis=1).max(axis=1)),
            "lower_wick_atr": div(pd.concat([o, c], axis=1).min(axis=1) - lo),
            "bull_score": col("bull_score", 0),
            "bear_score": col("bear_score", 0),
            "score_diff": col("bull_score", 0) - col("bear_score", 0),
            "bos_up": col("bos_up", False).astype(float),
            "bos_down": col("bos_down", False).astype(float),
            "sweep_high": col("sweep_high", False).astype(float),
            "sweep_low": col("sweep_low", False).astype(float),
            "bars_since_bos_up": _bars_since(col("bos_up", False).astype(bool)),
            "bars_since_bos_down": _bars_since(col("bos_down", False).astype(bool)),
            "bars_since_sweep_low": _bars_since(col("sweep_low", False).astype(bool)),
            "bars_since_sweep_high": _bars_since(col("sweep_high", False).astype(bool)),
            "dist_last_swing_high_atr": div(c - last_sh),
            "dist_last_swing_low_atr": div(c - last_sl),
            "day_range_pos": day_pos,
            "streak": streak,
            "realized_vol_atr": div(c * c.pct_change().rolling(20).std()),
            "dist_pdh_atr": div(c - pd.Series(pdh_arr, index=work.index)),
            "dist_pdl_atr": div(c - pd.Series(pdl_arr, index=work.index)),
            "dist_dayopen_atr": div(c - pd.Series(day_open_arr, index=work.index)),
            "dist_orb_high_atr": div(c - pd.Series(orbh_arr, index=work.index)),
            "dist_orb_low_atr": div(c - pd.Series(orbl_arr, index=work.index)),
            "atr_pctile_100": atr.rolling(100).rank(pct=True),
            "sma50_slope_10_atr": div(col("sma_50", np.nan) - col("sma_50", np.nan).shift(10)),
            "in_killzone": [1.0 if is_in_kill_zone(ts, DEFAULT_KILL_ZONES) else 0.0 for ts in work["timestamp"]],
            "bias_lean": col("bias_lean", 0).astype(float),
            "dist_idm_high_atr": div(c - col("idm_high", np.nan)),
            "dist_idm_low_atr": div(c - col("idm_low", np.nan)),
            "sweep_idm_high": col("sweep_idm_high", False).astype(float),
            "sweep_idm_low": col("sweep_idm_low", False).astype(float),
            "dist_ith_atr": div(c - col("ith", np.nan)),
            "dist_itl_atr": div(c - col("itl", np.nan)),
            "ote_bull": col("ote_bull", False).astype(float),
            "ote_bear": col("ote_bear", False).astype(float),
            "ote_retrace_pos": col("ote_retrace_pos", 0.5),
            "prev_day_dir_atr": div(pd.Series(prev_dir_arr, index=work.index)),
            "dist_prev_day_open_atr": div(c - pd.Series(prev_open_arr, index=work.index)),
            "volume_ratio": vol_ratio.clip(0, 10),
            "minute_sin": np.sin(2 * np.pi * minute_of_day / 1440.0),
            "minute_cos": np.cos(2 * np.pi * minute_of_day / 1440.0),
        }
    )
    return feats.replace([np.inf, -np.inf], np.nan)[FEATURES]


def make_labels(df: pd.DataFrame, entry_minutes: int, horizon_minutes: int = 30,
                sl_atr_mult: float = 0.9, rr: float = 1.5) -> np.ndarray:
    """Triple-barrier label: 1 = target before stop, 0 = stop first, NaN = timeout."""
    n = len(df)
    y = np.full(n, np.nan)
    horizon_bars = max(1, int(round(horizon_minutes / max(1, entry_minutes))))
    c = df["close"].to_numpy(dtype=float)
    h = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    atr = df["atr"].to_numpy(dtype=float) if "atr" in df else np.full(n, np.nan)
    bull = df["bull_score"].to_numpy(dtype=float) if "bull_score" in df else np.zeros(n)
    bear = df["bear_score"].to_numpy(dtype=float) if "bear_score" in df else np.zeros(n)
    times = list(df["timestamp"])
    for i in range(n):
        if np.isnan(atr[i]) or atr[i] <= 0 or bull[i] == bear[i]:
            continue
        direction_ce = bull[i] > bear[i]
        sl = sl_atr_mult * atr[i]
        tp = sl * rr
        for j in range(i + 1, min(n, i + horizon_bars + 1)):
            if times[j].date() != times[i].date():
                break
            if direction_ce:
                if lo[j] <= c[i] - sl:
                    y[i] = 0.0
                    break
                if h[j] >= c[i] + tp:
                    y[i] = 1.0
                    break
            else:
                if h[j] >= c[i] + sl:
                    y[i] = 0.0
                    break
                if lo[j] <= c[i] - tp:
                    y[i] = 1.0
                    break
    return y


def _make_model():
    try:
        from lightgbm import LGBMClassifier

        return LGBMClassifier(
            n_estimators=300, learning_rate=0.05, num_leaves=31,
            min_child_samples=20, subsample=0.8, subsample_freq=1,
            colsample_bytree=0.8, reg_lambda=1.0,
            random_state=42, n_jobs=-1, verbose=-1,
        )
    except Exception:
        return HistGradientBoostingClassifier(
            learning_rate=0.05, max_iter=300, max_leaf_nodes=31,
            min_samples_leaf=20, l2_regularization=1.0, random_state=42,
        )


def train_and_score(analysis_df: pd.DataFrame, signals_df: pd.DataFrame,
                    entry_minutes: int, horizon_minutes: int = 30,
                    sl_atr_mult: float = 0.9, rr: float = 1.5):
    """Expanding walk-forward folds with purged training + isotonic calibration.

    Returns (signals_with_ai_prob, metrics_dict, last_fold_model_or_None).
    Probabilities exist only on out-of-fold test bars.
    """
    out = signals_df.copy() if signals_df is not None else pd.DataFrame()
    out["ai_target_prob"] = np.nan
    metrics = {"ai_status": "insufficient_data", "folds": 0, "train_rows": 0,
               "test_rows": 0, "test_accuracy": None, "test_auc": None}
    if analysis_df is None or len(analysis_df) < 200:
        return out, metrics, None

    feats = make_features(analysis_df)
    y = make_labels(analysis_df, entry_minutes, horizon_minutes, sl_atr_mult, rr)
    horizon_bars = max(1, int(round(horizon_minutes / max(1, entry_minutes))))
    valid = np.where(~np.isnan(y) & feats["dist_sma50_atr"].notna().to_numpy())[0]
    if len(valid) < 150 or len(set(y[valid])) < 2:
        return out, metrics, None

    n = len(valid)
    fold_starts = [0.40, 0.55, 0.70, 0.85]
    oof_prob: dict[int, float] = {}
    oof_true: list[float] = []
    oof_pred: list[float] = []
    last_model = None
    folds_done = 0
    train_rows_total = 0

    for fi, frac in enumerate(fold_starts):
        train_end_pos = int(frac * n)
        test_end_pos = int((frac + 0.15) * n) if fi < len(fold_starts) - 1 else n
        test_idx = valid[train_end_pos:test_end_pos]
        if len(test_idx) < 20:
            continue
        # purge: drop training labels whose forward window overlaps the test fold
        purge_before = test_idx[0] - horizon_bars
        train_idx = valid[:train_end_pos]
        train_idx = train_idx[train_idx < purge_before]
        if len(train_idx) < 100 or len(set(y[train_idx])) < 2:
            continue
        # calibration split inside the training window (chronological, purged)
        cal_start_pos = int(len(train_idx) * 0.80)
        cal_idx = train_idx[cal_start_pos:]
        fit_idx = train_idx[:cal_start_pos]
        fit_idx = fit_idx[fit_idx < (cal_idx[0] - horizon_bars if len(cal_idx) else train_idx[-1])]
        if len(fit_idx) < 60 or len(set(y[fit_idx])) < 2:
            fit_idx, cal_idx = train_idx, np.array([], dtype=int)

        model = _make_model()
        model.fit(feats.iloc[fit_idx], y[fit_idx])
        raw_test = model.predict_proba(feats.iloc[test_idx])[:, 1]
        if len(cal_idx) >= 30 and len(set(y[cal_idx])) == 2:
            raw_cal = model.predict_proba(feats.iloc[cal_idx])[:, 1]
            iso = IsotonicRegression(out_of_bounds="clip")
            iso.fit(raw_cal, y[cal_idx])
            prob_test = np.clip(iso.predict(raw_test), 0.01, 0.99)
        else:
            prob_test = np.clip(raw_test, 0.01, 0.99)

        for k, p in zip(test_idx, prob_test):
            oof_prob[int(k)] = float(p)
        oof_true.extend(y[test_idx].tolist())
        oof_pred.extend(prob_test.tolist())
        last_model = model
        folds_done += 1
        train_rows_total += int(len(train_idx))

    if folds_done == 0 or not oof_prob:
        return out, metrics, None

    oof_true_arr = np.array(oof_true)
    oof_pred_arr = np.array(oof_pred)
    metrics = {
        "ai_status": "trained_walkforward",
        "folds": int(folds_done),
        "train_rows": int(train_rows_total),
        "test_rows": int(len(oof_true_arr)),
        "test_accuracy": round(float(accuracy_score(oof_true_arr, (oof_pred_arr >= 0.5).astype(float))), 4),
        "test_auc": round(float(roc_auc_score(oof_true_arr, oof_pred_arr)), 4)
        if len(set(oof_true_arr.tolist())) == 2 else None,
        "test_positive_rate": round(float(np.mean(oof_true_arr)), 4),
    }
    if len(out):
        prob_by_time = {
            analysis_df["timestamp"].iloc[k]: p for k, p in oof_prob.items()
        }
        out["ai_target_prob"] = out["timestamp"].map(prob_by_time)
    return out, metrics, last_model
