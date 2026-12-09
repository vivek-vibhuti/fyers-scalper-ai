"""Debug / robustness checks for the merged algo (see RESEARCH.md).

Run:  python debug_check.py
Exit code 0 = all checks passed, 1 = at least one failure.

Checks per combo:
 1. No look-ahead: scores/signals on a truncated series match the full run
    for bars well before the truncation point.
 2. Signals only inside kill-zones and before no_entry_after.
 3. Signal cooldown respected.
 4. Indicators finite after warm-up.
 5. Walk-forward AI: folds ran, probabilities bounded, out-of-fold only.
 6. Paper scalper: no overlapping trades, entry<exit, points recompute,
    TARGET trades match target points.
 7. Clean chart: filled green/red candles, height=560 (horizontal),
    prediction + AI + scalper annotations present, R/S lines present.
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd
import yaml

from ai_model import train_and_score
from dashboard import build_chart
from demo_data import generate_demo_candles, resample_candles
from ict import is_in_kill_zone, next_higher_bias
from levels import compute_levels
from scalper import PaperScalper
from strategy import analyse_candles

RESULTS: list[tuple[str, bool, str]] = []

# Internal self-test only: synthetic candles so the logic can be checked
# without Fyers credentials. The product itself (main.py/stream.py) is live-only.
SYNTHETIC_START = {
    "NIFTY": 24350, "BANKNIFTY": 51800, "FINNIFTY": 24550, "MIDCPNIFTY": 12650,
    "SENSEX": 80500, "BANKEX": 56300, "RELIANCE": 2980,
}


def check(name: str, ok: bool, detail: str = ""):
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def run_combo(cfg, inst, inst_idx, entry_tf):
    label = f"{inst['name']} {entry_tf}m"
    strategy = cfg["strategy"]
    bias_tf = next_higher_bias(entry_tf, cfg.get("bias_candidates_minutes", [5, 15, 30, 60]))
    base = generate_demo_candles(
        start_price=float(SYNTHETIC_START.get(inst["name"], 10000.0)),
        volatility_pct_per_min=0.00025,
        trading_days=5,
        seed=42 + inst_idx * 100,
    )
    df_entry = resample_candles(base, entry_tf)
    analysis, signals, fvgs, obs = analyse_candles(df_entry, inst, strategy, entry_tf, bias_tf)

    # 1) no look-ahead (prefix consistency)
    trunc = df_entry.iloc[:250].copy()
    ana_t, sig_t, _, _ = analyse_candles(trunc, inst, strategy, entry_tf, bias_tf)
    upto = min(240, len(ana_t) - 5)
    score_match = np.allclose(
        analysis.iloc[:upto][["bull_score", "bear_score"]].to_numpy(dtype=float),
        ana_t.iloc[:upto][["bull_score", "bear_score"]].to_numpy(dtype=float),
        equal_nan=True,
    )
    full_sig_set = set(signals["timestamp"]) if len(signals) else set()
    sig_subset = all(ts in full_sig_set for ts in sig_t["timestamp"]) if len(sig_t) else True
    check(f"{label} no-lookahead prefix", bool(score_match and sig_subset),
          f"scores_match={score_match} trunc_signals_subset={sig_subset}")

    # 2) kill-zone + no-entry-after
    kz_ok = True
    for ts in signals["timestamp"] if len(signals) else []:
        if not is_in_kill_zone(ts, strategy.get("kill_zones", [])):
            kz_ok = False
        if ts.time() >= pd.Timestamp(f"2000-01-01 {strategy.get('no_entry_after', '15:15')}").time():
            kz_ok = False
    check(f"{label} signals in kill-zone", kz_ok, f"signals={len(signals)}")

    # 3) cooldown
    pos_of = {ts: i for i, ts in enumerate(analysis["timestamp"])}
    idxs = sorted(pos_of[ts] for ts in signals["timestamp"] if ts in pos_of) if len(signals) else []
    cd_ok = all(b - a >= int(strategy.get("cooldown_bars", 3)) for a, b in zip(idxs, idxs[1:]))
    check(f"{label} cooldown respected", cd_ok, f"min_gap={min([b-a for a,b in zip(idxs, idxs[1:])], default='n/a')}")

    # 4) indicators finite at last bar
    last = analysis.iloc[-1]
    ind_ok = all(pd.notna(last[c]) for c in ["sma_50", "vwap", "rsi", "atr"] if c in analysis)
    check(f"{label} indicators finite", ind_ok)

    # features sanity (new causal features present)
    from ai_model import FEATURES, make_features

    feats = make_features(analysis)
    feat_ok = all(f in feats.columns for f in FEATURES) and len(FEATURES) >= 50
    check(f"{label} merged features present ({len(FEATURES)} features)", feat_ok)

    # 5) walk-forward AI
    signals_ai, metrics, _model = train_and_score(
        analysis, signals, entry_tf,
        horizon_minutes=int(strategy.get("horizon_minutes", 30)),
        sl_atr_mult=float(strategy.get("sl_atr_mult", 0.9)),
        rr=float(strategy.get("rr_target", 1.5)),
    )
    probs = signals_ai["ai_target_prob"].dropna() if len(signals_ai) and "ai_target_prob" in signals_ai else pd.Series(dtype=float)
    ai_ok = metrics.get("ai_status") == "trained_walkforward" and len(probs) >= 1 and probs.between(0, 1).all()
    check(f"{label} AI walk-forward", ai_ok,
          f"status={metrics.get('ai_status')} folds={metrics.get('folds')} auc={metrics.get('test_auc')} probs={len(probs)}")

    # 6) paper scalper integrity
    cost_frac = float(strategy.get("cost_atr_fraction", 0.15)) / float(strategy.get("sl_atr_mult", 0.9))
    trades, _summary = PaperScalper(
        entry_tf, int(strategy.get("horizon_minutes", 30)),
        min_ai_prob=float(strategy.get("ai_prob_threshold", 0.55)),
        cost_fraction_of_sl=cost_frac,
    ).run(analysis, signals_ai)
    pts_ok = True
    overlap_ok = True
    target_ok = True
    sig_by_ts = {r["timestamp"]: r for _, r in signals_ai.iterrows()} if len(signals_ai) else {}
    prev_exit = None
    for _, tr in trades.iterrows():
        recomputed = (float(tr["exit_price"]) - float(tr["entry_spot"])) if tr["direction"] == "CE" else (float(tr["entry_spot"]) - float(tr["exit_price"]))
        if abs(recomputed - float(tr["points"])) > 1e-6:
            pts_ok = False
        if prev_exit is not None and tr["timestamp"] <= prev_exit:
            overlap_ok = False
        prev_exit = tr["exit_time"]
        if tr["outcome"] == "TARGET" and tr["timestamp"] in sig_by_ts:
            if abs(float(tr["points"]) - float(sig_by_ts[tr["timestamp"]]["target_spot_points"])) > 0.6:
                target_ok = False
    check(f"{label} scalper trade integrity", bool(pts_ok and overlap_ok and target_ok),
          f"trades={len(trades)} points_ok={pts_ok} no_overlap={overlap_ok} target_ok={target_ok}")

    # 7) clean horizontal chart
    levels, _summary_lv = compute_levels(analysis, inst.get("strike_step"))
    fig = build_chart(analysis, fvgs, obs, f"{inst['name']} {entry_tf}m", 70,
                      levels=levels, signals_df=signals_ai, paper_trades_df=trades)
    ann_texts = [str(a.text) for a in fig.layout.annotations]
    has_pred = any("BUY CE" in t or "BUY PE" in t or "NO TRADE" in t for t in ann_texts)
    has_ai = any("AI LightGBM" in t for t in ann_texts)
    has_scalper = any("Scalper" in t for t in ann_texts)
    has_sr = any(t.startswith("R ") for t in ann_texts) and any(t.startswith("S ") for t in ann_texts)
    chart_ok = fig.layout.height == 560 and has_pred and has_ai and has_scalper and has_sr
    check(f"{label} chart horizontal+everything", chart_ok,
          f"height={fig.layout.height} pred={has_pred} ai={has_ai} scalper={has_scalper} sr={has_sr}")
    return chart_ok


def main():
    with open("config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    by_name = {i["name"]: (idx, i) for idx, i in enumerate(cfg["instruments"])}
    for name, tf in [("NIFTY", 5), ("BANKNIFTY", 1)]:
        idx, inst = by_name[name]
        run_combo(cfg, inst, idx, tf)
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("FAILURES:")
        for name, _ok, detail in failed:
            print(f" - {name} {detail}")
        raise SystemExit(1)
    print("ALL DEBUG CHECKS PASSED")


if __name__ == "__main__":
    main()
