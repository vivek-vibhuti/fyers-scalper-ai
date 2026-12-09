"""Institutional flows: FII/DII daily data from NSE (not provided by Fyers).

Primary source: https://www.nseindia.in/api/fiidiiTradeReact
(long format: date, category, buyValue, sellValue, netValue, in crores).
Fallback: a local CSV at data/fii_dii.csv — either long format like the
API, or wide format with columns date,fii_net_cr,dii_net_cr.
All functions fail soft (empty DataFrame) so a network block never
breaks the dashboard run.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

NSE_FII_DII_URL = "https://www.nseindia.in/api/fiidiiTradeReact"
COLUMNS = ["date", "category", "buy_cr", "sell_cr", "net_cr"]


def _normalise_long(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=COLUMNS)
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(df.get("date"), errors="coerce", dayfirst=True),
            "category": df.get("category", ""),
            "buy_cr": pd.to_numeric(df.get("buyValue", df.get("buy_cr")), errors="coerce"),
            "sell_cr": pd.to_numeric(df.get("sellValue", df.get("sell_cr")), errors="coerce"),
            "net_cr": pd.to_numeric(df.get("netValue", df.get("net_cr")), errors="coerce"),
        }
    )
    return out.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)


def fetch_fii_dii(timeout: int = 15) -> pd.DataFrame:
    """Fetch latest FII/DII rows from NSE. NSE may block bots - fails soft."""
    try:
        import requests

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        session = requests.Session()
        session.get("https://www.nseindia.in", headers=headers, timeout=timeout)
        resp = session.get(NSE_FII_DII_URL, headers=headers, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list) or not data:
            return pd.DataFrame(columns=COLUMNS)
        return _normalise_long(pd.DataFrame(data))
    except Exception as exc:
        print(f"  ! NSE FII/DII fetch failed ({exc}); continuing without it")
        return pd.DataFrame(columns=COLUMNS)


def load_fii_dii_csv(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    try:
        raw = pd.read_csv(path)
    except Exception as exc:
        print(f"  ! FII/DII csv read failed ({exc})")
        return pd.DataFrame(columns=COLUMNS)
    cols = {c.lower(): c for c in raw.columns}
    if "category" in cols:  # long format, like the NSE API
        return _normalise_long(raw)
    # wide format: date,fii_net_cr,dii_net_cr (or fii_net/dii_net)
    date_col = cols.get("date")
    fii_col = next((cols[k] for k in ("fii_net_cr", "fii_net", "fii") if k in cols), None)
    dii_col = next((cols[k] for k in ("dii_net_cr", "dii_net", "dii") if k in cols), None)
    if not date_col or not fii_col:
        return pd.DataFrame(columns=COLUMNS)
    rows = []
    for _, r in raw.iterrows():
        rows.append({"date": r[date_col], "category": "FII/FPI", "buyValue": None,
                     "sellValue": None, "netValue": r[fii_col]})
        if dii_col:
            rows.append({"date": r[date_col], "category": "DII", "buyValue": None,
                         "sellValue": None, "netValue": r[dii_col]})
    return _normalise_long(pd.DataFrame(rows))
