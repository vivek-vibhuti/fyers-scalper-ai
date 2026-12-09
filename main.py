"""Main runner: real Fyers candles for all instruments x timeframes.

Get a token first:  python auth.py --client-id XXXX-100 --secret-key KEY
(or set FYERS_CLIENT_ID / FYERS_ACCESS_TOKEN env).

Examples:
  python main.py
  python main.py --instruments NIFTY,BANKNIFTY --timeframes 5,15
  python main.py --days 10
  python main.py --scalper-live --instruments NIFTY --timeframes 5
"""
from __future__ import annotations

import argparse
import copy
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ai_model import train_and_score
from backtest import evaluate_signals
from dashboard import build_chart, build_dashboard
from fyers_client import FyersClient, FyersClientError
from ict import next_higher_bias
from institutional import fetch_fii_dii, load_fii_dii_csv
from levels import compute_levels
from orders import OrderLimits, run_live_orders
from scalper import PaperScalper, run_live_scalper_poll
from strategy import analyse_candles

BASE_DIR = Path(__file__).resolve().parent
SIGNAL_COLS = [
    "timestamp", "instrument", "timeframe_minutes", "bias_timeframe_minutes",
    "direction", "spot", "atm_strike", "bull_score", "bear_score",
    "sl_spot_points", "target_spot_points", "sl_spot_price",
    "target_spot_price", "premium_sl_pct_suggestion", "reasons",
]


def load_config() -> dict:
    with open(BASE_DIR / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def parse_args():
    p = argparse.ArgumentParser(description="Fyers options scalping scanner (SMA + ICT), alert/paper mode")
    p.add_argument("--instruments", type=str, default="ALL",
                   help="comma list e.g. NIFTY,BANKNIFTY,RELIANCE or ALL")
    p.add_argument("--timeframes", type=str, default=None,
                   help="comma list minutes e.g. 1,5,15 (default from config)")
    p.add_argument("--days", type=int, default=None,
                   help="calendar lookback days of Fyers history (default 10)")
    p.add_argument("--threshold", type=float, default=None, help="override signal score threshold")
    p.add_argument("--no-ai", action="store_true", help="skip ML model scoring (faster)")
    p.add_argument("--scalper-live", action="store_true",
                   help="live polling PAPER scalper loop (needs Fyers token, no real orders)")
    p.add_argument("--iterations", type=int, default=1, help="scalper-live / trade-live polls (0 = forever)")
    p.add_argument("--poll-seconds", type=int, default=60, help="seconds between live polls")
    p.add_argument("--trade-live", action="store_true",
                   help="PLACE REAL Fyers orders on fresh signals (needs trading app + orders.enabled)")
    p.add_argument("--yes", action="store_true", help="skip the REAL-ORDER confirmation prompt")
    p.add_argument("--order-dry-run", action="store_true",
                   help="with --trade-live: compute and log the order without sending it")
    p.add_argument("--output-dir", type=str, default=str(BASE_DIR / "outputs"))
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    strategy_cfg = copy.deepcopy(cfg["strategy"])
    if args.threshold is not None:
        strategy_cfg["signal_threshold"] = args.threshold

    instruments = cfg["instruments"]
    if args.instruments.upper() != "ALL":
        wanted = {s.strip().upper() for s in args.instruments.split(",") if s.strip()}
        instruments = [i for i in instruments if i["name"].upper() in wanted]
        if not instruments:
            raise SystemExit(f"No matching instruments for {args.instruments}. Check config.yaml names.")

    entry_tfs = (
        [int(x) for x in args.timeframes.split(",") if x.strip()]
        if args.timeframes else list(cfg["entry_timeframes_minutes"])
    )
    bias_candidates = list(cfg.get("bias_candidates_minutes", [5, 15, 30, 60]))
    live = True
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    charts_dir = out_dir / "charts"

    days = args.days or 10
    to_date = pd.Timestamp.today().date()
    from_date = (pd.Timestamp.today() - pd.Timedelta(days=int(days))).date()
    client = FyersClient()
    print(f"LIVE Fyers mode: {from_date} to {to_date}, instruments={[i['name'] for i in instruments]}, TF={entry_tfs}")
    institutional_all = pd.DataFrame()
    fii_df = fetch_fii_dii()
    if len(fii_df) == 0:
        fii_df = load_fii_dii_csv(BASE_DIR / "data" / "fii_dii.csv")

    if args.trade_live:
        orders_cfg = cfg.get("orders", {}) or {}
        if not orders_cfg.get("enabled") and not args.order_dry_run:
            raise SystemExit(
                "Real orders are disabled. Set 'orders.enabled: true' in config.yaml "
                "(and use a Fyers trading app token). Use --order-dry-run to preview without sending."
            )
        run_live_orders(
            client, instruments, int(entry_tfs[0]), strategy_cfg,
            OrderLimits.from_config(orders_cfg),
            iterations=int(args.iterations), poll_seconds=int(args.poll_seconds),
            lookback_days=int(days), yes=bool(args.yes), out_dir=out_dir,
            dry_run=bool(args.order_dry_run),
        )
        return

    if args.scalper_live:
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"SCALPER LIVE (paper only): TF={entry_tfs[0]}m iterations={args.iterations} poll={args.poll_seconds}s")
        trades = run_live_scalper_poll(
            client, instruments, int(entry_tfs[0]), strategy_cfg,
            horizon_minutes=int(strategy_cfg.get("horizon_minutes", 30)),
            iterations=int(args.iterations), poll_seconds=int(args.poll_seconds),
            lookback_days=int(days),
            on_update=lambda fr, sm: print(f"  paper summary: {sm}"),
        )
        if trades is not None and len(trades):
            trades.to_csv(out_dir / "paper_trades_live.csv", index=False)
            print(f"Paper trades saved: {out_dir / 'paper_trades_live.csv'} ({len(trades)})")
        else:
            print("No closed paper trades in these polls. No real orders were placed.")
        return

    combo_data = {}   # (name, tf) -> dict(analysis, signals, fvgs, obs, summary, instrument)
    matrix_rows = []
    all_signals = []
    all_backtest = []
    all_paper = []
    ai_rows = []
    paper_rows = []
    models_dir = out_dir / "models"
    horizon_min = int(strategy_cfg.get("horizon_minutes", 30))

    for inst in instruments:
        for entry_tf in entry_tfs:
            bias_tf = next_higher_bias(int(entry_tf), bias_candidates)
            try:
                df_entry = client.get_candles(
                    inst["fyers_symbol"], str(entry_tf), str(from_date), str(to_date)
                )
            except FyersClientError as e:
                print(f"  ! {inst['name']} {entry_tf}m data failed: {e}")
                continue
            if df_entry is None or len(df_entry) < 60:
                print(f"  ! {inst['name']} {entry_tf}m: only {0 if df_entry is None else len(df_entry)} candles, skip")
                continue

            analysis, signals, fvgs, obs = analyse_candles(
                df_entry, inst, strategy_cfg, int(entry_tf), int(bias_tf)
            )
            # AI-drawn Support/Resistance + daily levels (chart/context)
            levels, levels_summary = compute_levels(analysis, inst.get("strike_step"))

            # ML brain: train on first 70%, attach out-of-sample AI prob to signals
            if args.no_ai:
                signals = signals.copy()
                signals["ai_target_prob"] = np.nan
                ai_metrics = {"ai_status": "disabled"}
            else:
                try:
                    signals, ai_metrics, model = train_and_score(
                        analysis, signals, int(entry_tf), horizon_minutes=horizon_min,
                        sl_atr_mult=float(strategy_cfg.get("sl_atr_mult", 0.9)),
                        rr=float(strategy_cfg.get("rr_target", 1.5)),
                    )
                    if model is not None:
                        try:
                            models_dir.mkdir(parents=True, exist_ok=True)
                            with open(models_dir / f"{inst['name']}_{entry_tf}m.pkl", "wb") as fh:
                                pickle.dump(model, fh)
                        except Exception as save_exc:
                            print(f"  ! model save {inst['name']} failed: {save_exc}")
                except Exception as ai_exc:
                    print(f"  ! AI {inst['name']} {entry_tf}m failed: {ai_exc}")
                    signals = signals.copy()
                    signals["ai_target_prob"] = np.nan
                    ai_metrics = {"ai_status": "error"}
            ai_rows.append(
                {"instrument": inst["name"], "timeframe_minutes": int(entry_tf),
                 "bias_timeframe_minutes": int(bias_tf), **ai_metrics}
            )

            # Fully-scalper PAPER execution (one position at a time per combo)
            paper_trades, paper_summary = PaperScalper(
                int(entry_tf), horizon_min,
                min_ai_prob=float(strategy_cfg.get("ai_prob_threshold", 0.55)),
                cost_fraction_of_sl=float(strategy_cfg.get("cost_atr_fraction", 0.15)) / float(strategy_cfg.get("sl_atr_mult", 0.9)),
            ).run(analysis, signals)
            paper_rows.append(
                {"instrument": inst["name"], "timeframe_minutes": int(entry_tf),
                 "bias_timeframe_minutes": int(bias_tf), **paper_summary}
            )
            if len(paper_trades):
                all_paper.append(paper_trades)

            results, summary = evaluate_signals(
                analysis, signals, int(entry_tf),
                horizon_minutes=horizon_min,
            )
            key = (inst["name"], int(entry_tf))
            combo_data[key] = {
                "analysis": analysis, "signals": signals, "fvgs": fvgs,
                "obs": obs, "summary": summary, "instrument": inst,
                "entry_tf": int(entry_tf), "bias_tf": int(bias_tf),
                "levels": levels, "levels_summary": levels_summary,
                "ai_metrics": ai_metrics, "paper_summary": paper_summary,
                "paper_trades": paper_trades,
            }
            matrix_rows.append(
                {
                    "instrument": inst["name"],
                    "fyers_symbol": inst["fyers_symbol"],
                    "timeframe_minutes": int(entry_tf),
                    "bias_timeframe_minutes": int(bias_tf),
                    "candles": int(len(analysis)),
                    **summary,
                }
            )
            if len(signals):
                all_signals.append(signals)
            if len(results):
                all_backtest.append(results)
            print(
                f"  {inst['name']:12s} {entry_tf:>2}m (bias {bias_tf}m): "
                f"candles={len(analysis)} signals={len(signals)} "
                f"expectancy={summary['expectancy_points']} pts/trade total={summary['total_points']} pts "
                f"paper={paper_summary['trades']} AI={ai_metrics.get('ai_status')}"
            )

    if not combo_data:
        raise SystemExit(
            "No combos could be run. Check your Fyers token (run auth.py), symbols and market-data permission."
        )

    matrix = pd.DataFrame(matrix_rows)
    signals_all = (
        pd.concat(all_signals, ignore_index=True) if all_signals
        else pd.DataFrame(columns=SIGNAL_COLS)
    )
    backtest_all = pd.concat(all_backtest, ignore_index=True) if all_backtest else pd.DataFrame()
    paper_all = pd.concat(all_paper, ignore_index=True) if all_paper else pd.DataFrame()
    if len(paper_all):
        _pts = paper_all.sort_values("timestamp")["points"].to_numpy(dtype=float)
        _cum = np.cumsum(_pts)
        _peak = np.maximum.accumulate(np.insert(_cum, 0, 0.0))
        paper_agg = {
            "trades": int(len(paper_all)),
            "target_hits": int((paper_all["outcome"] == "TARGET").sum()),
            "target_rate_pct": round(float((paper_all["outcome"] == "TARGET").mean() * 100), 2),
            "positive_rate_pct": round(float((_pts > 0).mean() * 100), 2),
            "expectancy_points": round(float(_pts.mean()), 2),
            "total_points": round(float(_pts.sum()), 2),
            "max_drawdown_points": round(float((_peak[1:] - _cum).max()), 2),
        }
    else:
        paper_agg = {"trades": 0, "expectancy_points": 0.0, "total_points": 0.0,
                     "target_rate_pct": 0.0, "max_drawdown_points": 0.0}

    # Best combo: most reliable first (>=5 trades), else any with trades, else first
    def pick_best(df: pd.DataFrame):
        if len(df) == 0:
            return None
        eligible = df[df["trades"] >= 5]
        pool = eligible if len(eligible) else df[df["trades"] > 0]
        if len(pool) == 0:
            return next(iter(combo_data.keys()))
        best = pool.sort_values(
            ["expectancy_points", "total_points", "trades"], ascending=False
        ).iloc[0]
        return (best["instrument"], int(best["timeframe_minutes"]))

    best_key = pick_best(matrix)
    print(f"\nBest combo (spot-proxy backtest): {best_key}")

    # Per-combo charts (only combos that produced signals; always include best)
    chart_links = []
    charts_dir.mkdir(parents=True, exist_ok=True)
    for key, data in combo_data.items():
        if len(data["signals"]) == 0 and key != best_key:
            continue
        title = (
            f"{key[0]} {key[1]}m (bias {data['bias_tf']}m) — "
            f"SMA+ICT signals={len(data['signals'])} expectancy={data['summary']['expectancy_points']} pts"
        )
        fig = build_chart(
            data["analysis"], data["fvgs"], data["obs"], title,
            threshold=float(strategy_cfg.get("signal_threshold", 70)),
            levels=data.get("levels"),
            signals_df=data.get("signals"), paper_trades_df=data.get("paper_trades"),
        )
        fname = f"{key[0]}_{key[1]}m.html"
        fig.write_html(charts_dir / fname, include_plotlyjs="cdn", full_html=True,
                       config=dict(displayModeBar=False))
        chart_links.append(f'<li><a href="charts/{fname}">{key[0]} {key[1]}m</a></li>')
        if key == best_key:
            best_fig = fig
    if "best_fig" not in locals():  # best combo had no signals: build its chart anyway
        data = combo_data[best_key]
        best_fig = build_chart(
            data["analysis"], data["fvgs"], data["obs"],
            f"{best_key[0]} {best_key[1]}m (bias {data['bias_tf']}m)",
            threshold=float(strategy_cfg.get("signal_threshold", 70)),
            levels=data.get("levels"),
            signals_df=data.get("signals"), paper_trades_df=data.get("paper_trades"),
        )

    scanner = matrix.sort_values(
        ["expectancy_points", "total_points", "trades"], ascending=False
    ).reset_index(drop=True)

    signals_all.to_csv(out_dir / "signals.csv", index=False)
    matrix.to_csv(out_dir / "backtest_matrix.csv", index=False)
    scanner.to_csv(out_dir / "scanner.csv", index=False)
    if len(backtest_all):
        backtest_all.to_csv(out_dir / "backtest_trades.csv", index=False)
    if len(signals_all):
        signals_all.sort_values("timestamp").to_csv(out_dir / "signals_by_time.csv", index=False)
    if ai_rows:
        pd.DataFrame(ai_rows).to_csv(out_dir / "ai_metrics.csv", index=False)
    if paper_rows:
        pd.DataFrame(paper_rows).to_csv(out_dir / "paper_summary_by_combo.csv", index=False)
    if len(paper_all):
        paper_all.sort_values("timestamp").to_csv(out_dir / "paper_trades.csv", index=False)

    # Live: ATM symbols from option chain (best-effort, never fails the run)
    if live and client is not None:
        atm_rows = []
        institutional_rows = []
        for inst in instruments:
            try:
                resp = client.get_option_chain(inst["fyers_symbol"], strike_count=10)
                atm_rows.append({"instrument": inst["name"], **client.parse_atm(resp)})
                institutional_rows.append({"instrument": inst["name"], **client.parse_institutional(resp)})
            except Exception as e:
                print(f"  ! option chain {inst['name']} failed: {e}")
        if atm_rows:
            pd.DataFrame(atm_rows).to_csv(out_dir / "option_chain_atm.csv", index=False)
        if institutional_rows:
            institutional_all = pd.DataFrame(institutional_rows)
            institutional_all.to_csv(out_dir / "institutional.csv", index=False)

    best_data = combo_data[best_key]
    dash_path = build_dashboard(
        scanner, signals_all, best_fig, out_dir / "dashboard.html",
        mode_label="LIVE Fyers candles (alert/paper)",
        threshold=float(strategy_cfg.get("signal_threshold", 70)),
        chart_links_html=("<ul>" + "".join(chart_links) + "</ul>") if chart_links else "",
        best_levels=(best_data.get("levels"), best_data.get("levels_summary")),
        paper_summary=paper_agg,
        paper_trades_df=paper_all if len(paper_all) else None,
        institutional_df=institutional_all if institutional_all is not None and len(institutional_all) else None,
        fii_dii_df=fii_df if fii_df is not None and len(fii_df) else None,
        ai_metrics_df=pd.DataFrame(ai_rows) if ai_rows else None,
    )

    print("\n--- Scanner top 5 (spot-proxy expectancy) ---")
    top_cols = ["instrument", "timeframe_minutes", "trades", "target_rate_pct",
                "expectancy_points", "total_points", "max_drawdown_points"]
    print(scanner[[c for c in top_cols if c in scanner.columns]].head(5).to_string(index=False))
    print(f"\nOutputs in: {out_dir}")
    print(f"  Dashboard : {dash_path}")
    print(f"  Signals   : {out_dir / 'signals.csv'} ({len(signals_all)} signals)")
    print(f"  Paper     : {out_dir / 'paper_trades.csv'} ({len(paper_all)} paper trades, expectancy={paper_agg['expectancy_points']} pts)")
    print(f"  AI metrics: {out_dir / 'ai_metrics.csv'}")
    print(f"  Matrix    : {out_dir / 'backtest_matrix.csv'}")
    print(f"  Charts    : {charts_dir}")
    print("\nReminder: alert/paper mode only. Backtest is spot points, not option premium P&L. No profit guarantee.")


if __name__ == "__main__":
    main()
