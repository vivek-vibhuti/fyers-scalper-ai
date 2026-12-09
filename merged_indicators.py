"""User indicators as algo features (merged with the researched algo).

Computes, from a candles DataFrame with lowercase
open/high/low/close/volume columns (the project's format):
  TEMA 9, EMA 5/20, Bollinger(100, 2.5), MACD(12,26,9 EMA),
  StochRSI(8,8,3,3), SMA 9/21/50, VWAP (session), ATR(14)
plus per-indicator votes (-1/+1) and the combined USER score (-6..+6)
used by the Pine v3 indicator, so Python backtests and the
LightGBM model (ai_model.py) can consume exactly the same logic.

The main 56-feature model is unchanged; append these columns when
you want the AI to also learn from the user-indicator votes.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def tema(series: pd.Series, n: int = 9) -> pd.Series:
    e1 = series.ewm(span=n, adjust=False).mean()
    e2 = e1.ewm(span=n, adjust=False).mean()
    e3 = e2.ewm(span=n, adjust=False).mean()
    return 3 * e1 - 3 * e2 + e3


def stoch_rsi(close: pd.Series, rsi_len: int = 8, stoch_len: int = 8,
              k_smooth: int = 3, d_smooth: int = 3) -> tuple[pd.Series, pd.Series]:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / rsi_len, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / rsi_len, adjust=False).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    lo = rsi.rolling(stoch_len).min()
    hi = rsi.rolling(stoch_len).max()
    stoch = (rsi - lo) / (hi - lo).replace(0, np.nan) * 100
    k = stoch.rolling(k_smooth).mean()
    d = k.rolling(d_smooth).mean()
    return k, d


def add_user_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with user-indicator + algo-layer columns added."""
    out = df.copy()
    c = out["close"].astype(float)
    h = out["high"].astype(float)
    l = out["low"].astype(float)

    # --- user indicators ---
    out["tema9"] = tema(c, 9)
    out["ema5"] = c.ewm(span=5, adjust=False).mean()
    out["ema20"] = c.ewm(span=20, adjust=False).mean()

    basis = c.rolling(100).mean()
    dev = 2.5 * c.rolling(100).std()
    out["bb_basis"] = basis
    out["bb_upper"] = basis + dev
    out["bb_lower"] = basis - dev
    out["bb_pctb"] = (c - out["bb_lower"]) / (out["bb_upper"] - out["bb_lower"]).replace(0, np.nan)

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    out["macd"] = macd
    out["macd_signal"] = macd.ewm(span=9, adjust=False).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    k, d = stoch_rsi(c)
    out["stochrsi_k"] = k
    out["stochrsi_d"] = d

    # --- algo layer ---
    out["sma9"] = c.rolling(9).mean()
    out["sma21"] = c.rolling(21).mean()
    out["sma50"] = c.rolling(50).mean()

    ts = pd.to_datetime(out["timestamp"]) if "timestamp" in out else None
    if ts is not None:
        day = ts.dt.normalize()
    else:
        day = pd.Series(np.arange(len(out)), index=out.index)
    tp = (h + l + c) / 3.0
    vol = out["volume"].astype(float) if "volume" in out else pd.Series(1.0, index=out.index)
    pv = (tp * vol).groupby(day).cumsum()
    vv = vol.groupby(day).cumsum()
    out["vwap"] = pv / vv.replace(0, np.nan)

    prev_close = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_close).abs(), (l - prev_close).abs()], axis=1).max(axis=1)
    out["atr14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()

    # --- votes + combined user score (matches Pine v3) ---
    out["vote_tema"] = np.where(c > out["tema9"], 1, -1)
    out["vote_ema"] = np.where(out["ema5"] > out["ema20"], 1, -1)
    out["vote_bb"] = np.where(c > out["bb_basis"], 1, -1)
    out["vote_macd"] = np.where(out["macd"] > out["macd_signal"], 1, -1)
    out["vote_stoch"] = np.where(out["stochrsi_k"] > out["stochrsi_d"], 1, -1)
    out["vote_vwap"] = np.where(c > out["vwap"], 1, -1)
    out["user_score"] = (
        out["vote_tema"] + out["vote_ema"] + out["vote_bb"]
        + out["vote_macd"] + out["vote_stoch"] + out["vote_vwap"]
    )
    return out
