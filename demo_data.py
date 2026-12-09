"""Synthetic intraday candles for demo/testing, plus timeframe resampling."""
from __future__ import annotations

import numpy as np
import pandas as pd


def generate_demo_candles(
    start_price: float,
    volatility_pct_per_min: float = 0.00025,
    trading_days: int = 5,
    seed: int = 42,
    market_open: str = "09:15",
    market_close: str = "15:30",
) -> pd.DataFrame:
    """Generate 1-minute bars with intraday trend / pullback / continuation phases.

    This is ONLY so the dashboard works before you connect Fyers.
    It is not real market data and proves nothing about profits.
    """
    rng = np.random.default_rng(seed)
    end = pd.Timestamp.today().normalize()
    dates = pd.bdate_range(end=end, periods=trading_days)
    open_t = pd.Timestamp(f"{dates[0].date()} {market_open}")
    close_t = pd.Timestamp(f"{dates[0].date()} {market_close}")
    bars_per_day = int((close_t - open_t).total_seconds() // 60)

    rows = []
    price = float(start_price) * (1 + rng.normal(0, 0.001))
    for day in dates:
        price *= 1 + rng.normal(0, 0.0015)  # overnight gap
        # Three phases: morning move, midday pullback, afternoon move
        morning_move = rng.normal(0, 0.004)
        phases = [
            (0, 120, morning_move),
            (120, 255, -morning_move * rng.uniform(0.3, 0.7)),
            (255, bars_per_day, rng.normal(0, 0.0035)),
        ]
        drift = np.zeros(bars_per_day)
        for s, e, total in phases:
            if e > s:
                drift[s:e] = total / (e - s)
        day_start = pd.Timestamp(f"{day.date()} {market_open}")
        for m in range(bars_per_day):
            vol = volatility_pct_per_min * rng.uniform(0.7, 1.35)
            pct = drift[m] + rng.normal(0, vol)
            o = price
            c = price * (1 + pct)
            h = max(o, c) * (1 + abs(rng.normal(0, vol * 0.6)))
            l = min(o, c) * (1 - abs(rng.normal(0, vol * 0.6)))
            rows.append(
                {
                    "timestamp": day_start + pd.Timedelta(minutes=m),
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "volume": int(rng.integers(800, 6000)),
                }
            )
            price = c
    return pd.DataFrame(rows)


def resample_candles(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Aggregate 1m (or any) candles to `minutes` bars, bar-start timestamp."""
    if minutes <= 1 or len(df) == 0:
        return df.reset_index(drop=True).copy()
    work = df.set_index("timestamp").sort_index()
    agg = (
        work.resample(f"{int(minutes)}min")
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .dropna()
        .reset_index()
    )
    return agg
