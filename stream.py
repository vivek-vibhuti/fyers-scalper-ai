"""Live streaming run: Fyers Data Socket ticks -> 1m candles merged with history
-> SMA+ICT analysis -> AI meta-scores -> chart, all on REAL data.

Examples:
  python stream.py --seconds 120
  python stream.py --instruments NIFTY,BANKNIFTY --seconds 300 --timeframe 5
  python stream.py --seconds 60 --instruments NIFTY --timeframe 5 --no-ai

Requires a token from auth.py (or FYERS_CLIENT_ID / FYERS_ACCESS_TOKEN env).
No real orders are placed.
"""
from __future__ import annotations

import argparse
import copy
from pathlib import Path

import pandas as pd
import yaml

from ai_model import train_and_score
from dashboard import build_chart
from fyers_client import FyersClient, FyersClientError
from ict import next_higher_bias
from levels import compute_levels
from live_feed import LiveFeed, TickAggregator
from scalper import PaperScalper
from strategy import analyse_candles

BASE_DIR = Path(__file__).resolve().parent


def load_config() -> dict:
    with open(BASE_DIR / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def parse_args():
    p = argparse.ArgumentParser(description="Fyers Data Socket streaming scalper (real data, paper only)")
    p.add_argument("--instruments", default="NIFTY", help="comma list from config.yaml (default NIFTY)")
    p.add_argument("--seconds", type=int, default=120, help="how long to collect live ticks")
    p.add_argument("--timeframe", type=int, default=5, help="entry timeframe in minutes (default 5)")
    p.add_argument("--days", type=int, default=5, help="history lookback days to merge with the live tail")
    p.add_argument("--no-ai", action="store_true", help="skip the LightGBM meta-scoring")
    p.add_argument("--output-dir", default=str(BASE_DIR / "outputs" / "live"))
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    strategy_cfg = copy.deepcopy(cfg["strategy"])
    by_name = {i["name"].upper(): i for i in cfg["instruments"]}
    wanted = [s.strip().upper() for s in args.instruments.split(",") if s.strip()]
    instruments = [by_name[w] for w in wanted if w in by_name]
    if not instruments:
        raise SystemExit(f"No matching instruments. Available: {sorted(by_name)}")
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    client = FyersClient()  # token from env or data/.fyers_token.json
    entry_tf = int(args.timeframe)
    bias_tf = next_higher_bias(entry_tf, cfg.get("bias_candidates_minutes", [5, 15, 30, 60]))
    symbols = [i["fyers_symbol"] for i in instruments]

    print(f"STREAMING real Fyers Data Socket for {args.seconds}s: {symbols}")
    agg = TickAggregator()
    feed = LiveFeed(client.client_id, client.access_token, symbols, aggregator=agg)
    feed.start(run_seconds=args.seconds)
    print(f"[feed] {agg.tick_count} ticks received")

    to_date = pd.Timestamp.today().date()
    from_date = (pd.Timestamp.today() - pd.Timedelta(days=int(args.days))).date()
    for inst in instruments:
        name, sym = inst["name"], inst["fyers_symbol"]
        try:
            hist = client.get_candles(sym, "1", str(from_date), str(to_date))
        except FyersClientError as exc:
            print(f"  ! {name}: history failed ({exc})")
            continue
        streamed_1m = agg.candles(sym)
        if len(streamed_1m):
            # prefer streamed candles for overlapping minutes (fresh live data)
            merged = pd.concat([hist, streamed_1m.drop(columns=["symbol"])], ignore_index=True)
            merged = merged.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp")
        else:
            merged = hist
            print(f"  ! {name}: no live ticks in this window - history only (market closed?)")
        df_entry = (
            merged.set_index("timestamp").resample(f"{entry_tf}min")
            .agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                 close=("close", "last"), volume=("volume", "sum"))
            .dropna().reset_index()
        )
        if len(df_entry) < 60:
            print(f"  ! {name}: only {len(df_entry)} candles after merge - skipping analysis")
            continue
        analysis, signals, fvgs, obs = analyse_candles(df_entry, inst, strategy_cfg, entry_tf, bias_tf)
        levels, _lv_summary = compute_levels(analysis, inst.get("strike_step"))
        if not args.no_ai:
            signals, ai_metrics, _model = train_and_score(
                analysis, signals, entry_tf,
                horizon_minutes=int(strategy_cfg.get("horizon_minutes", 30)),
                sl_atr_mult=float(strategy_cfg.get("sl_atr_mult", 0.9)),
                rr=float(strategy_cfg.get("rr_target", 1.5)),
            )
            print(f"  {name}: AI {ai_metrics.get('ai_status')} folds={ai_metrics.get('folds')} "
                  f"auc={ai_metrics.get('test_auc')}")
        trades, paper = PaperScalper(
            entry_tf, int(strategy_cfg.get("horizon_minutes", 30)),
            min_ai_prob=float(strategy_cfg.get("ai_prob_threshold", 0.55)),
            cost_fraction_of_sl=float(strategy_cfg.get("cost_atr_fraction", 0.15)) / float(strategy_cfg.get("sl_atr_mult", 0.9)),
        ).run(analysis, signals)
        fig = build_chart(
            analysis, fvgs, obs,
            f"{name} {entry_tf}m LIVE (bias {bias_tf}m) - signals={len(signals)}",
            threshold=float(strategy_cfg.get("signal_threshold", 70)),
            levels=levels, signals_df=signals, paper_trades_df=trades,
        )
        chart_path = out_dir / f"{name}_{entry_tf}m_live.html"
        fig.write_html(chart_path, include_plotlyjs="cdn", full_html=True, config=dict(displayModeBar=False))
        merged.to_csv(out_dir / f"{name}_1m_merged.csv", index=False)
        signals.to_csv(out_dir / f"{name}_{entry_tf}m_signals.csv", index=False)
        if len(trades):
            trades.to_csv(out_dir / f"{name}_{entry_tf}m_paper_trades.csv", index=False)
        print(f"  {name}: {len(df_entry)} candles, {len(signals)} signals, paper trades={paper['trades']} "
              f"expectancy={paper.get('expectancy_points')} pts -> {chart_path}")


if __name__ == "__main__":
    main()
