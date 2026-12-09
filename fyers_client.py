"""Fyers API v3 client (official fyers-apiv3 SDK).

Token handling: read from environment variables only.
  FYERS_CLIENT_ID      e.g. XC4XXXXM-100  (from your Fyers API app)
  FYERS_ACCESS_TOKEN   daily token generated via the Fyers login flow

Never paste a real token into code or commit it. Tokens expire daily
per Fyers flow; regenerate before live use.

Install:  python -m pip install fyers-apiv3
Docs:     https://fyers.in/api-docs/v3/
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

TOKEN_FILE = Path(__file__).resolve().parent / "data" / ".fyers_token.json"


class FyersClientError(RuntimeError):
    pass


def load_saved_token(path: Path = TOKEN_FILE) -> dict:
    """Read the token saved by auth.py (never committed - data/ is local)."""
    try:
        if path.exists():
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("access_token"):
                return data
    except Exception:
        pass
    return {}


def save_token(client_id: str, access_token: str, path: Path = TOKEN_FILE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"client_id": client_id, "access_token": access_token}, f)
    try:  # best effort on Windows: restrict to the current user
        import subprocess

        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:F"],
            capture_output=True, check=False,
        )
    except Exception:
        pass
    return path


class FyersClient:
    def __init__(self, client_id: str | None = None, access_token: str | None = None):
        saved = load_saved_token()
        self.client_id = client_id or os.getenv("FYERS_CLIENT_ID", "") or saved.get("client_id", "")
        self.access_token = access_token or os.getenv("FYERS_ACCESS_TOKEN", "") or saved.get("access_token", "")
        self._model = None

    def _require(self):
        if not self.client_id or not self.access_token:
            raise FyersClientError(
                "Fyers credentials missing. Run 'python auth.py --client-id ... --secret-key ...' "
                "or set env FYERS_CLIENT_ID and FYERS_ACCESS_TOKEN (see README)."
            )
        if self._model is None:
            try:
                from fyers_apiv3 import fyersModel
            except ImportError as e:
                raise FyersClientError(
                    "fyers-apiv3 not installed. Run: python -m pip install fyers-apiv3"
                ) from e
            self._model = fyersModel.FyersModel(
                client_id=self.client_id,
                token=self.access_token,
                is_async=False,
                log_path="",
            )
        return self._model

    def get_candles(
        self,
        symbol: str,
        resolution: str,
        range_from: str,
        range_to: str,
    ) -> pd.DataFrame:
        """Historical candles. Dates as YYYY-MM-DD. Returns naive IST timestamps."""
        fyers = self._require()
        data = {
            "symbol": symbol,
            "resolution": str(resolution),
            "date_format": "1",
            "range_from": str(range_from),
            "range_to": str(range_to),
            "cont_flag": "1",
        }
        try:
            response = fyers.history(data=data)
        except Exception as e:  # SDK raises/prints in various ways
            raise FyersClientError(f"Fyers history failed for {symbol}: {e}") from e
        if not response or response.get("s") != "ok" or not response.get("candles"):
            msg = (response or {}).get("message", "empty/no-data response")
            raise FyersClientError(f"Fyers history failed for {symbol}: {msg}")
        df = pd.DataFrame(
            response["candles"],
            columns=["epoch", "open", "high", "low", "close", "volume"],
        )
        df["timestamp"] = (
            pd.to_datetime(df["epoch"], unit="s", utc=True)
            .dt.tz_convert("Asia/Kolkata")
            .dt.tz_localize(None)
        )
        return df[["timestamp", "open", "high", "low", "close", "volume"]].sort_values(
            "timestamp"
        ).reset_index(drop=True)

    def get_option_chain(self, symbol: str, strike_count: int = 5, greeks: bool = True) -> dict:
        fyers = self._require()
        data = {
            "symbol": symbol,
            "strikecount": int(strike_count),
            "timestamp": "",
            "greeks": "1" if greeks else "0",
        }
        response = fyers.optionchain(data=data)
        if not response or response.get("s") != "ok":
            msg = (response or {}).get("message", "empty/no-data response")
            raise FyersClientError(f"Fyers optionchain failed for {symbol}: {msg}")
        return response

    @staticmethod
    def parse_atm(response: dict) -> dict:
        """Extract spot + ATM CE/PE symbols from an optionchain response."""
        data = (response or {}).get("data", {}) or {}
        chain = data.get("optionsChain", []) or []
        spot_row = next((c for c in chain if c.get("option_type") == ""), None)
        spot = float(spot_row["ltp"]) if spot_row else None
        strikes = sorted({float(c["strike_price"]) for c in chain if c.get("strike_price", -1) > 0})
        atm = min(strikes, key=lambda k: abs(k - spot)) if strikes and spot is not None else None
        ce = next((c for c in chain if c.get("strike_price") == atm and c.get("option_type") == "CE"), None)
        pe = next((c for c in chain if c.get("strike_price") == atm and c.get("option_type") == "PE"), None)
        return {
            "spot": spot,
            "atm_strike": atm,
            "atm_ce_symbol": ce.get("symbol") if ce else None,
            "atm_pe_symbol": pe.get("symbol") if pe else None,
            "atm_ce_ltp": ce.get("ltp") if ce else None,
            "atm_pe_ltp": pe.get("ltp") if pe else None,
            "atm_ce_delta": ((ce or {}).get("greeks") or {}).get("delta"),
            "atm_pe_delta": ((pe or {}).get("greeks") or {}).get("delta"),
            "india_vix": (data.get("indiavixData") or {}).get("ltp"),
        }

    @staticmethod
    def parse_institutional(response: dict) -> dict:
        """Institutional positioning from an option-chain response.

        PCR (OI & volume), Max Pain, India VIX, highest-OI CE/PE strikes
        (commonly watched resistance/support strikes), ATM IVs.
        """
        data = (response or {}).get("data", {}) or {}
        chain = data.get("optionsChain", []) or []
        spot_row = next((c for c in chain if c.get("option_type") == ""), None)
        spot = float(spot_row["ltp"]) if spot_row and spot_row.get("ltp") is not None else None
        opts = [c for c in chain if c.get("option_type") in ("CE", "PE")]

        def total(rows, key):
            return float(sum(float(r.get(key) or 0) for r in rows))

        ce = [r for r in opts if r["option_type"] == "CE"]
        pe = [r for r in opts if r["option_type"] == "PE"]
        ce_oi, pe_oi = total(ce, "oi"), total(pe, "oi")
        ce_vol, pe_vol = total(ce, "volume"), total(pe, "volume")

        strikes = sorted({float(r["strike_price"]) for r in opts if float(r.get("strike_price") or 0) > 0})
        max_pain = None
        if strikes and opts:
            best = None
            for cand in strikes:
                pain = 0.0
                for r in opts:
                    k = float(r["strike_price"])
                    oi = float(r.get("oi") or 0)
                    if r["option_type"] == "CE":
                        pain += oi * max(cand - k, 0.0)
                    else:
                        pain += oi * max(k - cand, 0.0)
                if best is None or pain < best[1]:
                    best = (cand, pain)
            max_pain = best[0] if best else None

        def top_oi_strike(rows):
            if not rows:
                return None
            return float(max(rows, key=lambda r: float(r.get("oi") or 0)).get("strike_price"))

        atm_iv_ce = atm_iv_pe = None
        if spot is not None and strikes:
            atm = min(strikes, key=lambda k: abs(k - spot))
            for r in opts:
                if float(r.get("strike_price") or -1) == atm:
                    iv = (r.get("greeks") or {}).get("iv")
                    if r["option_type"] == "CE":
                        atm_iv_ce = iv
                    elif r["option_type"] == "PE":
                        atm_iv_pe = iv
        return {
            "spot": spot,
            "india_vix": (data.get("indiavixData") or {}).get("ltp"),
            "pcr_oi": round(pe_oi / ce_oi, 4) if ce_oi > 0 else None,
            "pcr_volume": round(pe_vol / ce_vol, 4) if ce_vol > 0 else None,
            "max_pain": max_pain,
            "resistance_oi_strike": top_oi_strike(ce),
            "support_oi_strike": top_oi_strike(pe),
            "atm_iv_ce": atm_iv_ce,
            "atm_iv_pe": atm_iv_pe,
            "call_oi_total": ce_oi,
            "put_oi_total": pe_oi,
        }

    # ------------------------------------------------------------------
    # Trading (needs a TRADING app with Order Placement permission; a
    # non-trading app is rejected by Fyers). Callers must gate these with
    # explicit user consent and risk limits - see orders.py.
    # ------------------------------------------------------------------
    def place_order(
        self,
        symbol: str,
        qty: int,
        side: int = 1,
        order_type: int = 2,
        product_type: str = "INTRADAY",
        limit_price: float = 0.0,
        stop_price: float = 0.0,
        validity: str = "DAY",
        order_tag: str = "scalper",
        stop_loss: float = 0.0,
        take_profit: float = 0.0,
        disclosed_qty: int = 0,
        offline_order: bool = False,
        slice_order: bool = False,
    ) -> dict:
        """Place a single order (docs: /api-docs/v3/api/trading/order-placement/sync/single-order/).

        side: 1=Buy, -1=Sell · order_type: 1=Limit, 2=Market, 3=SL-M, 4=SL-L.
        qty must be a multiple of lot size for derivatives. Prices must be
        multiples of the symbol tick size.
        """
        fyers = self._require()
        if not symbol or int(qty) <= 0:
            raise FyersClientError(f"Invalid order: symbol={symbol!r} qty={qty!r}")
        data = {
            "symbol": symbol,
            "qty": int(qty),
            "type": int(order_type),
            "side": int(side),
            "productType": product_type,
            "limitPrice": float(limit_price),
            "stopPrice": float(stop_price),
            "validity": validity,
            "disclosedQty": int(disclosed_qty),
            "offlineOrder": bool(offline_order),
            "orderTag": order_tag,
            "isSliceOrder": bool(slice_order),
        }
        if stop_loss:
            data["stopLoss"] = float(stop_loss)
        if take_profit:
            data["takeProfit"] = float(take_profit)
        try:
            response = fyers.place_order(data=data)
        except Exception as exc:
            raise FyersClientError(f"Fyers place_order failed for {symbol}: {exc}") from exc
        if not isinstance(response, dict) or response.get("s") != "ok":
            msg = (response or {}).get("message", "empty response") if isinstance(response, dict) else response
            raise FyersClientError(f"Order rejected for {symbol}: {msg}")
        return response

    def place_option_buy(self, symbol: str, qty: int, **kwargs) -> dict:
        """Market BUY of an option symbol (CE/PE) with optional TPSL."""
        return self.place_order(symbol=symbol, qty=qty, side=1, **kwargs)

    def get_positions(self) -> dict:
        fyers = self._require()
        response = fyers.positions()
        if not isinstance(response, dict) or response.get("s") != "ok":
            raise FyersClientError(f"Fyers positions failed: {(response or {}).get('message') if isinstance(response, dict) else response}")
        return response

    def net_position_qty(self, symbol: str) -> int:
        """Net open quantity for a symbol (0 when flat or not found)."""
        for pos in self.get_positions().get("netPositions", []) or []:
            if pos.get("symbol") == symbol:
                try:
                    return int(float(pos.get("netQty") or 0))
                except (TypeError, ValueError):
                    return 0
        return 0
