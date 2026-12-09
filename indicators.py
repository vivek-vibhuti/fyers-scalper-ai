"""Basic indicators: SMA, EMA, intraday VWAP, RSI, ATR."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    return rsi.where(avg_loss != 0, 100.0)


def add_indicators(
    df: pd.DataFrame,
    sma_periods=(9, 21, 50),
    ema_periods=(9, 21),
    rsi_period: int = 14,
    atr_period: int = 14,
) -> pd.DataFrame:
    """Return a copy with indicator columns. Expects timestamp/open/high/low/close/volume."""
    out = df.copy().sort_values("timestamp").reset_index(drop=True)
    close = out["close"].astype(float)

    for p in sma_periods:
        out[f"sma_{p}"] = close.rolling(p).mean()
    for p in ema_periods:
        out[f"ema_{p}"] = close.ewm(span=p, adjust=False).mean()

    typical = (out["high"].astype(float) + out["low"].astype(float) + close) / 3.0
    # Index candles often have zero volume: fall back to volume=1 for VWAP maths.
    vol = out["volume"].astype(float).where(out["volume"].astype(float) > 0, 1.0)
    day = out["timestamp"].dt.date
    cum_tp_vol = (typical * vol).groupby(day).cumsum()
    cum_vol = vol.groupby(day).cumsum()
    out["vwap"] = cum_tp_vol / cum_vol

    out["rsi"] = _rsi(close, rsi_period)

    prev_close = close.shift(1)
    tr = pd.concat(
        [
            out["high"].astype(float) - out["low"].astype(float),
            (out["high"].astype(float) - prev_close).abs(),
            (out["low"].astype(float) - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["atr"] = tr.ewm(alpha=1 / atr_period, min_periods=atr_period, adjust=False).mean()
    return out
