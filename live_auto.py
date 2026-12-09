"""Realtime permission-based auto buy/sell (semi-automatic execution).

Flow per poll (default every 60s, on each fresh closed-candle signal):
  1. Strategy (SMA + ICT score) + LightGBM AI probability
  2. Affordable-strike picker: nearest strike to spot whose 1-lot cost
     fits the capital cap (default: premium*lot <= 92% of capital,
     prefer |delta| >= 0.18) instead of ATM-only
  3. PERMISSION GATE: writes outputs/live_signal.json and waits for
     your YES (permission.json file, or terminal input). Timeout = skip.
  4. Only on YES -> RealOrderExecutor places the order with broker-side
     TPSL (orders.py gates still apply: AI prob, daily cap, exposure).
  5. Exit monitoring: broker TPSL always protects; discretionary exits
     (spot back through entry level, or 15:10 time exit) also require
     your permission before a market sell is sent.

Modes:
  dry-run (default): signals + permission flow happen, NO orders sent.
      python live_auto.py --dry-run --iterations 0
  live: needs orders.enabled: true in config.yaml + TRADING-app token
      (python auth.py ...) + typed YES at startup:
      python live_auto.py --live --yes --capital 10000

Permission via chat: when a signal fires, this script writes
outputs/live_signal.json and waits. Reply YES in chat and the operator
(assistant or you) writes outputs/permission.json:
  {"signal_id": "<id from live_signal.json>", "decision": "YES"}
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import pandas as pd
import yaml

from fyers_client import FyersClient, FyersClientError
from ict import next_higher_bias
from strategy import analyse_candles

# NOTE: ai_model (sklearn/lightgbm) and orders imports are done lazily inside
# functions so --help / startup / picker tests never depend on sklearn DLLs
# (Windows Application Control intermittently blocks sklearn's histogram DLL).

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"


# ---------------------------------------------------------------------------
def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def pick_instruments(cfg: dict, names: str | None) -> list[dict]:
    insts = cfg.get("instruments", []) or []
    if not names or names.strip().upper() == "ALL":
        return insts
    wanted = [n.strip().upper() for n in names.split(",") if n.strip()]
    picked = [i for i in insts if str(i.get("name", "")).upper() in wanted]
    missing = [n for n in wanted if n not in {str(i.get("name", "")).upper() for i in picked}]
    if missing:
        raise SystemExit(f"Instrument(s) not in config.yaml: {', '.join(missing)}")
    return picked


def make_signal_id(instrument: str, direction: str, ts) -> str:
    return f"{instrument}-{direction}-{pd.Timestamp(ts).strftime('%Y%m%d%H%M')}"


# ---------------------------------------------------------------------------
# Affordable strike selection (budget-aware; default executor is ATM-only)
# ---------------------------------------------------------------------------
def select_affordable_strike(chain_response: dict, direction: str,
                             lot_size: int, capital: float) -> dict | None:
    """Nearest strike to spot in `direction` whose 1-lot cost fits capital.

    Prefer candidates with |delta| >= 0.18 (real trading strikes, not
    lottery tickets); fall back to nearest affordable otherwise.
    """
    data = (chain_response or {}).get("data", {}) or {}
    rows = data.get("optionsChain", []) or []
    spot_row = next((c for c in rows if c.get("option_type") == ""), None)
    spot = float(spot_row["ltp"]) if spot_row and spot_row.get("ltp") else None
    if spot is None or not lot_size:
        return None
    cap = float(capital) * 0.92
    cands = []
    for r in rows:
        if r.get("option_type") != direction or not r.get("strike_price"):
            continue
        ltp = float(r.get("ltp") or 0)
        if ltp <= 0 or ltp * int(lot_size) > cap:
            continue
        delta = float(((r.get("greeks") or {}).get("delta") or 0.0))
        cands.append({
            "symbol": r.get("symbol"), "strike": float(r["strike_price"]),
            "ltp": ltp, "delta": delta, "cost": round(ltp * int(lot_size), 2),
            "spot": spot, "dist": abs(float(r["strike_price"]) - spot),
        })
    if not cands:
        return None
    strong = [c for c in cands if abs(c["delta"]) >= 0.18]
    pool = strong or cands
    pool.sort(key=lambda c: c["dist"])
    return pool[0]


def build_option_info(chain_response: dict, chosen: dict, direction: str) -> dict:
    """option_info for RealOrderExecutor with the chosen strike injected
    as the ATM symbol on the traded side (executor stays unchanged)."""
    info = FyersClient.parse_atm(chain_response)
    if direction == "CE":
        info["atm_ce_symbol"] = chosen["symbol"]
        info["atm_ce_ltp"] = chosen["ltp"]
        info["atm_ce_delta"] = chosen["delta"]
    else:
        info["atm_pe_symbol"] = chosen["symbol"]
        info["atm_pe_ltp"] = chosen["ltp"]
        info["atm_pe_delta"] = chosen["delta"]
    return info


# ---------------------------------------------------------------------------
# Permission gate
# ---------------------------------------------------------------------------
def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def wait_for_permission(packet: dict, out_dir: Path, mode: str = "file",
                        timeout: int = 180, poll_seconds: int = 2) -> bool:
    """Wait for the user's YES for this exact signal. Timeout/NO = skip."""
    signal_path = out_dir / "live_signal.json"
    perm_path = out_dir / "permission.json"
    _atomic_write_json(signal_path, {**packet, "status": "PENDING_PERMISSION"})
    print("=" * 70)
    print(f"PERMISSION NEEDED [{packet.get('signal_id')}]")
    print(f"  {packet.get('instrument')} {packet.get('direction')} "
          f"{packet.get('option_symbol')} @ ~{packet.get('premium')}")
    print(f"  qty={packet.get('qty')} cost~Rs{packet.get('cost_inr')} "
          f"AI={packet.get('ai_prob')} score={packet.get('score')}")
    print(f"  SL premium~{packet.get('sl_premium')} TP premium~{packet.get('tp_premium')}")
    if mode == "file":
        print(f"  Approve: write YES to {perm_path} within {timeout}s "
              f"(or tell the assistant 'YES' in chat). NO/timeout = skipped.")
    print("=" * 70, flush=True)

    if mode == "none":
        print("[permission] mode=none -> auto-approved (testing only)")
        return True
    if mode == "terminal":
        try:
            ans = input("Type YES to approve this trade (anything else = skip): ").strip()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans == "YES"

    # file mode
    deadline = time.time() + int(timeout)
    while time.time() < deadline:
        try:
            if perm_path.exists():
                data = json.loads(perm_path.read_text(encoding="utf-8"))
                sid = data.get("signal_id")
                if sid in (None, packet.get("signal_id")):
                    decision = str(data.get("decision", "")).strip().upper()
                    perm_path.unlink(missing_ok=True)
                    print(f"[permission] decision={decision} for {packet.get('signal_id')}")
                    return decision == "YES"
        except Exception:
            pass  # partial write by another process; keep waiting
        time.sleep(max(1, int(poll_seconds)))
    print(f"[permission] TIMEOUT after {timeout}s -> trade skipped")
    _atomic_write_json(signal_path, {**packet, "status": "SKIPPED_TIMEOUT"})
    return False


# ---------------------------------------------------------------------------
def write_status(out_dir: Path, payload: dict) -> None:
    try:
        _atomic_write_json(out_dir / "live_status.json", payload)
    except Exception:
        pass


def load_seen(out_dir: Path) -> set:
    p = out_dir / "live_auto_seen.json"
    try:
        if p.exists():
            return set(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        pass
    return set()


def save_seen(out_dir: Path, seen: set) -> None:
    try:
        _atomic_write_json(out_dir / "live_auto_seen.json", sorted(seen))
    except Exception:
        pass


# ---------------------------------------------------------------------------
def run_live_auto(client, cfg: dict, instruments: list[dict], entry_minutes: int,
                  limits: OrderLimits, capital: float, dry_run: bool = True,
                  iterations: int = 0, poll_seconds: int = 60,
                  permission_mode: str = "file", permission_timeout: int = 180,
                  lookback_days: int = 5, out_dir: Path | None = None,
                  auto_time_exit: bool = False) -> None:
    from ai_model import train_and_score
    from orders import RealOrderExecutor

    out_dir = Path(out_dir or BASE_DIR / "outputs")
    out_dir.mkdir(parents=True, exist_ok=True)
    executor = RealOrderExecutor(
        client, limits,
        state_path=out_dir / "orders_state.json",
        log_path=out_dir / "orders_log.csv",
        dry_run=dry_run,
    )
    seen = load_seen(out_dir)
    strategy_cfg = cfg.get("strategy", {}) or {}
    bias_candidates = [5, 15, 30, 60]

    print("=" * 70)
    print("PERMISSION AUTO MODE" + (" (dry run - no orders sent)" if dry_run else " (LIVE)"))
    print(f"capital cap=Rs{capital:.0f} lots={limits.lots} max_trades/day={limits.max_trades_per_day} "
          f"AI>= {limits.min_ai_prob:.2f} permission={permission_mode} (timeout {permission_timeout}s)")
    print(f"instruments={[i['name'] for i in instruments]} TF={entry_minutes}m poll={poll_seconds}s")
    print("=" * 70, flush=True)

    tracked: dict | None = None  # open position being monitored for exit prompts
    count = 0
    try:
        while iterations == 0 or count < iterations:
            count += 1
            to_date = pd.Timestamp.today().date()
            from_date = (pd.Timestamp.today() - pd.Timedelta(days=int(lookback_days))).date()
            write_status(out_dir, {"ts": str(pd.Timestamp.now()), "poll": count,
                                   "phase": "polling", "dry_run": dry_run,
                                   "open_position": tracked})
            # ---- discretionary exit prompt for an open tracked position ----
            if tracked and not dry_run:
                try:
                    qty_now = client.net_position_qty(tracked["symbol"])
                except Exception:
                    qty_now = tracked["qty"]
                if qty_now == 0:
                    print(f"[exit] {tracked['symbol']} closed (broker TPSL/fill). Monitoring cleared.")
                    tracked = None
                    executor.state["open"] = None
                    executor._save_state()
                else:
                    tracked["qty"] = int(qty_now)
                    # discretionary exit: spot back through entry level -> ask permission -> sell
                    try:
                        ec = client.get_candles(tracked["fyers_symbol"], str(entry_minutes),
                                                str(from_date), str(to_date))
                        spot_close = float(ec["close"].iloc[-1]) if len(ec) else None
                    except Exception:
                        spot_close = None
                    if spot_close is not None:
                        broke = (tracked["direction"] == "CE" and spot_close < tracked["entry_spot"]) or \
                                (tracked["direction"] == "PE" and spot_close > tracked["entry_spot"])
                        if broke:
                            exit_packet = {
                                "signal_id": f"{tracked['symbol']}-EXIT-{pd.Timestamp.now().strftime('%Y%m%d%H%M%S')}",
                                "instrument": tracked.get("instrument", ""),
                                "direction": f"EXIT-{tracked['direction']}",
                                "option_symbol": tracked["symbol"],
                                "premium": tracked["entry_premium"],
                                "qty": tracked["qty"], "cost_inr": tracked["entry_premium"] * tracked["qty"],
                                "spot": spot_close, "entry_spot": tracked["entry_spot"],
                                "ai_prob": "", "score": "",
                                "sl_premium": "", "tp_premium": tracked["entry_premium"],
                            }
                            if wait_for_permission(exit_packet, out_dir, mode=permission_mode,
                                                    timeout=permission_timeout):
                                try:
                                    resp = client.place_order(
                                        tracked["symbol"], tracked["qty"], side=-1, order_type=2,
                                        product_type=limits.product_type,
                                        order_tag="EXIT" + pd.Timestamp.now().strftime("%H%M%S"))
                                    print(f"[exit] sold {tracked['qty']} x {tracked['symbol']} "
                                          f"resp={resp}")
                                except Exception as exc:
                                    print(f"[exit] FAILED {tracked['symbol']}: {exc} "
                                          f"(broker TPSL still protecting)")
                                    resp = None
                                if resp is not None:
                                    tracked = None
                                    executor.state["open"] = None
                                    executor._save_state()

            for inst in instruments:
                try:
                    candles = client.get_candles(inst["fyers_symbol"], str(entry_minutes),
                                                 str(from_date), str(to_date))
                    if len(candles) < 60:
                        print(f"  ! {inst['name']}: only {len(candles)} candles, skip")
                        continue
                    bias_tf = next_higher_bias(int(entry_minutes), bias_candidates)
                    analysis, signals, _, _ = analyse_candles(
                        candles, inst, strategy_cfg, int(entry_minutes), int(bias_tf))
                    if len(signals) == 0:
                        continue
                    last_bar = analysis["timestamp"].iloc[-1]
                    fresh = signals[signals["timestamp"] == last_bar]
                    if len(fresh) == 0:
                        continue  # only act on the newest closed candle
                    sig0 = fresh.iloc[-1]
                    direction = str(sig0.get("direction", ""))
                    if direction not in ("CE", "PE"):
                        continue
                    signal_id = make_signal_id(inst["name"], direction, last_bar)
                    if signal_id in seen:
                        continue
                    seen.add(signal_id)
                    save_seen(out_dir, seen)

                    signals_ai, _m, _model = train_and_score(
                        analysis, signals, int(entry_minutes),
                        horizon_minutes=int(strategy_cfg.get("horizon_minutes", 30)),
                        sl_atr_mult=float(strategy_cfg.get("sl_atr_mult", 0.9)),
                        rr=float(strategy_cfg.get("rr_target", 1.5)),
                    )
                    fresh_ai = signals_ai[signals_ai["timestamp"] == last_bar] \
                        if len(signals_ai) else fresh
                    if len(fresh_ai) == 0:
                        print(f"  ! {inst['name']} {direction}: no AI row, skip")
                        continue
                    sig = fresh_ai.iloc[-1]
                    ai_prob = sig.get("ai_target_prob")
                    if ai_prob is None or pd.isna(ai_prob) or float(ai_prob) < limits.min_ai_prob:
                        print(f"  ! {inst['name']} {direction}: AI prob "
                              f"{ai_prob if ai_prob is None or pd.isna(ai_prob) else round(float(ai_prob),3)} "
                              f"< {limits.min_ai_prob} (or missing) -> no prompt")
                        continue

                    lot_size = int(inst.get("lot_size") or 0) or None
                    if not lot_size:
                        print(f"  ! {inst['name']}: lot_size unknown in config, skip")
                        continue
                    chain = client.get_option_chain(inst["fyers_symbol"], strike_count=25)
                    chosen = select_affordable_strike(chain, direction, lot_size, capital)
                    if not chosen:
                        print(f"  ! {inst['name']} {direction}: no strike fits Rs{capital:.0f} cap")
                        continue
                    entry_premium = float(chosen["ltp"])
                    sl_prem = round(round(entry_premium * (1 - limits.premium_sl_pct / 100.0) / 0.05) * 0.05, 2)
                    tp_prem = round(round((entry_premium + (entry_premium - sl_prem) * limits.rr_target) / 0.05) * 0.05, 2)
                    packet = {
                        "signal_id": signal_id, "instrument": inst["name"],
                        "direction": direction, "option_symbol": chosen["symbol"],
                        "strike": chosen["strike"], "premium": entry_premium,
                        "qty": int(limits.lots) * lot_size, "lot_size": lot_size,
                        "cost_inr": chosen["cost"], "spot": chosen["spot"],
                        "delta": chosen["delta"], "ai_prob": round(float(ai_prob), 3),
                        "score": sig.get("score", sig.get("bull_score", "")),
                        "sl_premium": sl_prem, "tp_premium": tp_prem,
                        "bar_time": str(last_bar), "dry_run": dry_run,
                    }
                    approved = wait_for_permission(packet, out_dir, mode=permission_mode,
                                                   timeout=permission_timeout)
                    if not approved:
                        continue
                    option_info = build_option_info(chain, chosen, direction)
                    resp = executor.maybe_enter(sig, option_info, lot_size=lot_size,
                                                ai_prob=ai_prob)
                    if resp is not None and tracked is None:
                        tracked = {"symbol": chosen["symbol"],
                                   "fyers_symbol": inst["fyers_symbol"],
                                   "instrument": inst["name"],
                                   "qty": int(limits.lots) * lot_size,
                                   "entry_premium": entry_premium,
                                   "entry_spot": float(chosen["spot"]),
                                   "direction": direction}
                    elif dry_run and resp is None:
                        print(f"[dry-run] {signal_id} approved but no order sent "
                              f"(executor log has the DRY_RUN row)")
                except FyersClientError as exc:
                    print(f"  ! {inst.get('name')}: {exc}")
                except Exception as exc:  # keep the loop alive
                    print(f"  ! {inst.get('name')} poll failed: {exc}")
            if iterations == 0 or count < iterations:
                time.sleep(poll_seconds)
    except KeyboardInterrupt:
        print("\nStopped by user (Ctrl+C). Open positions remain protected by broker TPSL.")
    write_status(out_dir, {"ts": str(pd.Timestamp.now()), "phase": "stopped",
                           "iterations_done": count, "open_position": tracked})
    print(f"Order log: {executor.log_path}")


# ---------------------------------------------------------------------------
def main() -> None:
    p = argparse.ArgumentParser(description="Realtime permission-based auto buy/sell (Fyers REST)")
    p.add_argument("--instruments", default="NIFTY", help="comma list e.g. NIFTY,BANKNIFTY or ALL")
    p.add_argument("--entry-minutes", type=int, default=None, help="entry timeframe minutes (default: config first)")
    p.add_argument("--capital", type=float, default=None, help="max Rs per trade (default: orders.max_premium_inr)")
    p.add_argument("--poll-seconds", type=int, default=60)
    p.add_argument("--iterations", type=int, default=0, help="polls (0 = forever)")
    p.add_argument("--lookback-days", type=int, default=5)
    p.add_argument("--permission", choices=["file", "terminal", "none"], default="file",
                   help="file = outputs/permission.json (chat-friendly); none = auto-approve (testing)")
    p.add_argument("--permission-timeout", type=int, default=180)
    p.add_argument("--dry-run", action="store_true", help="default: signals + prompts, no orders")
    p.add_argument("--live", action="store_true", help="place REAL orders after permission (needs orders.enabled)")
    p.add_argument("--yes", action="store_true", help="skip the startup LIVE confirmation")
    args = p.parse_args()

    if args.live and args.dry_run:
        raise SystemExit("Choose only one of --live / --dry-run")

    cfg = load_config()
    strategy_cfg = cfg.get("strategy", {}) or {}
    orders_cfg = cfg.get("orders", {}) or {}
    dry_run = not args.live
    if args.live and not orders_cfg.get("enabled"):
        raise SystemExit(
            "Live mode blocked: set orders.enabled: true in config.yaml "
            "(and use a Fyers TRADING app token). Use --dry-run to test safely.")

    instruments = pick_instruments(cfg, args.instruments)
    entry_minutes = int(args.entry_minutes or (cfg.get("entry_timeframes_minutes") or [5])[0])
    capital = float(args.capital or orders_cfg.get("max_premium_inr", 5000))
    from orders import OrderLimits

    limits = OrderLimits.from_config(orders_cfg)
    limits.max_premium_inr = capital

    client = FyersClient()
    if not client.client_id or not client.access_token:
        raise SystemExit(
            "Fyers credentials missing. Run: python auth.py --client-id XXXX-100 "
            "--secret-key YOUR_SECRET  (never share the secret in chat)")

    if args.live and not args.yes:
        ans = input("Type YES to enable LIVE permission-auto trading: ").strip()
        if ans != "YES":
            raise SystemExit("Aborted - no orders will be placed.")

    run_live_auto(client, cfg, instruments, entry_minutes, limits, capital,
                  dry_run=dry_run, iterations=int(args.iterations),
                  poll_seconds=int(args.poll_seconds), permission_mode=args.permission,
                  permission_timeout=int(args.permission_timeout),
                  lookback_days=int(args.lookback_days))


if __name__ == "__main__":
    main()
