"""Live Fyers Data Socket: real-time ticks aggregated into 1-minute candles.

Uses the official fyers-apiv3 Data Socket (websocket) - no polling.
Docs: https://fyers.in/api-docs/v3/api/websockets/

Note: the socket access token format is "CLIENT_ID:ACCESS_TOKEN".
Symbol limits are per user across connections (Standard 100, Prime 5000).
"""
from __future__ import annotations

import time

import pandas as pd

try:  # optional at import time so the rest of the app works without the SDK
    from fyers_apiv3.FyersWebsocket import data_ws
except Exception:  # pragma: no cover - depends on install
    data_ws = None

PRICE_KEYS = ("ltp", "last_price", "last_traded_price", "lastPrice")


class TickAggregator:
    """Aggregate ticks into 1-minute OHLCV candles (timestamp = bar start)."""

    def __init__(self):
        self._bars: dict[tuple[str, pd.Timestamp], dict] = {}
        self.tick_count = 0

    def on_tick(self, symbol: str, price: float, volume: float = 0.0, ts: pd.Timestamp | None = None) -> None:
        if price is None or not pd.notna(price):
            return
        ts = pd.Timestamp(ts) if ts is not None else pd.Timestamp.now()
        minute = ts.floor("min")
        key = (symbol, minute)
        bar = self._bars.get(key)
        self.tick_count += 1
        if bar is None:
            self._bars[key] = {
                "timestamp": minute, "symbol": symbol,
                "open": float(price), "high": float(price), "low": float(price),
                "close": float(price), "volume": float(volume or 0),
            }
        else:
            bar["high"] = max(bar["high"], float(price))
            bar["low"] = min(bar["low"], float(price))
            bar["close"] = float(price)
            bar["volume"] += float(volume or 0)

    def candles(self, symbol: str | None = None, drop_last: bool = False) -> pd.DataFrame:
        """Completed candles (drop_last=True removes the still-forming minute)."""
        rows = [b for (sym, _minute), b in self._bars.items() if symbol is None or sym == symbol]
        df = pd.DataFrame(rows)
        if len(df) == 0:
            return pd.DataFrame(columns=["timestamp", "symbol", "open", "high", "low", "close", "volume"])
        df = df.sort_values("timestamp").reset_index(drop=True)
        if drop_last and len(df):
            df = df.iloc[:-1].reset_index(drop=True)
        return df


class LiveFeed:
    """Thin wrapper over the Fyers Data Socket with reconnect and callbacks."""

    def __init__(self, client_id: str, access_token: str, symbols: list[str],
                 aggregator: TickAggregator | None = None,
                 litemode: bool = True, on_tick=None):
        if data_ws is None:
            raise RuntimeError("fyers-apiv3 is not installed. Run: python -m pip install fyers-apiv3")
        if not client_id or not access_token:
            raise RuntimeError("Missing Fyers credentials. Run auth.py first.")
        self.client_id = client_id
        self.access_token = access_token
        self.symbols = list(symbols)
        self.aggregator = aggregator or TickAggregator()
        self.litemode = litemode
        self.on_tick = on_tick
        self._socket = None
        self.errors: list[str] = []

    # --- socket callbacks ---
    def _on_connect(self):
        print(f"[feed] connected - subscribing {len(self.symbols)} symbol(s)")
        try:
            self._socket.subscribe(symbols=self.symbols, data_type="SymbolUpdate")
        except Exception as exc:  # keep alive even if subscribe fails
            self.errors.append(str(exc))
            print(f"[feed] subscribe failed: {exc}")

    def _on_message(self, message):
        if not isinstance(message, dict):
            return
        symbol = message.get("symbol", "")
        price = next((message[k] for k in PRICE_KEYS if message.get(k) is not None), None)
        volume = message.get("vol_traded_today") or message.get("volume") or 0
        self.aggregator.on_tick(symbol, price, volume)
        if self.on_tick:
            self.on_tick(symbol, price)

    def _on_error(self, message):
        self.errors.append(str(message))
        print(f"[feed] error: {message}")

    def _on_close(self, message):
        print(f"[feed] closed: {message}")

    def start(self, run_seconds: int | None = None):
        """Connect and block for run_seconds (None = until Ctrl+C). Returns the aggregator."""
        self._socket = data_ws.FyersDataSocket(
            access_token=f"{self.client_id}:{self.access_token}",
            log_path="",
            litemode=self.litemode,
            write_to_file=False,
            reconnect=True,
            on_connect=self._on_connect,
            on_close=self._on_close,
            on_error=self._on_error,
            onmessage=self._on_message,
        )
        self._socket.connect()
        try:
            if run_seconds:
                end = time.time() + int(run_seconds)
                while time.time() < end:
                    time.sleep(1)
            else:
                self._socket.keep_running()
        except KeyboardInterrupt:
            print("\n[feed] stopped by user")
        finally:
            try:
                self._socket.close_connection()
            except Exception:
                pass
        return self.aggregator
