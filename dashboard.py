"""Visualisation v3: 3D Next-Gen UI, Dark Pro, Chart First.

- Big fast price chart first (last 600 candles by default = no lag/clutter),
  with AI-drawn Support/Resistance zones + daily levels on top.
- 3D Scanner Terrain (Plotly Surface): instrument x timeframe x expectancy.
- AI Levels panel + Paper Scalper panel + top-10 scanner/signals panels.
- Lightweight JS only: IST clock + KPI count-up. No page reloads.
"""
from __future__ import annotations

import html
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from levels import levels_for_chart

BG = "#05060a"


def _select_zones(zones, limit):
    if not zones:
        return []
    active = [z for z in zones if not z.get("mitigated_time")]
    pool = active if active else list(zones)
    return sorted(pool, key=lambda z: z.get("created_idx", 0))[-limit:]


def _add_zone_shapes(fig, zones, last_time, color, opacity, limit):
    for z in _select_zones(zones, limit):
        x0 = z.get("created_time")
        x1 = z.get("mitigated_time") or last_time
        if x0 is None or x1 is None or x1 <= x0:
            continue
        fig.add_shape(
            type="rect", xref="x", yref="y", x0=x0, x1=x1,
            y0=z["bottom"], y1=z["top"],
            fillcolor=color, opacity=opacity, line=dict(width=0),
            row=1, col=1,
        )


def _add_level_shapes(fig, levels, last_time, current_price):
    """Draw AI levels: S/R zone rectangles + latest-day level lines + labels."""
    if not levels:
        return
    chart_levels = levels_for_chart(levels, last_time)

    # S/R zones: nearest 8 to current price only (readability)
    sr_zones = [lv for lv in chart_levels if lv["kind"] in ("sr_zone", "equal_highs", "equal_lows")]

    def dist(lv):
        if lv["bottom"] <= current_price <= lv["top"]:
            return 0.0
        return min(abs(current_price - lv["top"]), abs(current_price - lv["bottom"]))

    sr_zones = sorted(sr_zones, key=dist)[:8]
    annotations = []
    for lv in sr_zones:
        color = "rgba(242,54,69,1)" if lv["level_type"] == "resistance" else "rgba(46,189,133,1)"
        fig.add_shape(
            type="rect", xref="x", yref="y", x0=lv["x0"], x1=lv["x1"],
            y0=lv["bottom"], y1=lv["top"], fillcolor=color, opacity=0.10,
            line=dict(color=color, width=1), row=1, col=1,
        )
    # Daily / equilibrium / VWAP band lines (latest day segments)
    daily_kinds = {
        "prev_day_high", "prev_day_low", "day_open", "orb_high", "orb_low",
        "equilibrium", "vwap_band_high", "vwap_band_low",
    }
    line_levels = [lv for lv in chart_levels if lv["kind"] in daily_kinds]
    for lv in line_levels:
        color = {"resistance": "#f23645", "support": "#2ebd85", "neutral": "#9ec5ff"}[lv["level_type"]]
        fig.add_shape(
            type="line", xref="x", yref="y", x0=lv["x0"], x1=lv["x1"],
            y0=lv["price"], y1=lv["price"],
            line=dict(color=color, width=1.2, dash="dot"), row=1, col=1,
        )
        annotations.append((lv["price"], lv["label"], color))
    for lv in sr_zones[:4]:
        color = "#f23645" if lv["level_type"] == "resistance" else "#2ebd85"
        annotations.append((lv["price"], lv["label"], color))
    # de-clutter: suppress labels that sit on top of a kept label
    min_sep = abs(current_price) * 0.0008 if current_price else 0.0
    kept: list[tuple] = []
    for price, label, color in sorted(annotations, key=lambda a: -a[0]):
        if kept and abs(price - kept[-1][0]) < min_sep:
            continue
        kept.append((price, label, color))
    annotations = kept
    existing = list(fig.layout.annotations or [])
    fig.update_layout(
        annotations=existing + [
            dict(
                xref="x", yref="y", x=last_time, y=float(price), text=str(label),
                showarrow=False, xanchor="left", xshift=6, align="left",
                font=dict(size=10, color=color),
                bgcolor="rgba(19,23,34,0.82)", borderpad=3,
            )
            for price, label, color in annotations
        ]
    )


def _add_key_sr_lines(fig, levels, first_time, last_time, current_price):
    """Clean chart S/R: only the nearest Support and Resistance lines (2 lines total)."""
    if not levels or last_time is None or not current_price:
        return
    chart_levels = levels_for_chart(levels, last_time)
    zones = [
        lv for lv in chart_levels
        if lv["kind"] in ("sr_zone", "equal_highs", "equal_lows", "prev_day_high",
                          "prev_day_low", "orb_high", "orb_low")
    ]

    def res_price(lv):
        return lv["top"] if lv["bottom"] <= current_price <= lv["top"] else lv["bottom"]

    def sup_price(lv):
        return lv["bottom"] if lv["bottom"] <= current_price <= lv["top"] else lv["top"]

    res_candidates = [lv for lv in zones if lv["top"] > current_price]
    sup_candidates = [lv for lv in zones if lv["bottom"] < current_price]
    nearest_res = min(res_candidates, key=res_price) if res_candidates else None
    nearest_sup = max(sup_candidates, key=sup_price) if sup_candidates else None
    for lv, price, color, prefix in [
        (nearest_res, res_price(nearest_res) if nearest_res else None, "#f23645", "R"),
        (nearest_sup, sup_price(nearest_sup) if nearest_sup else None, "#089981", "S"),
    ]:
        if not lv or price is None:
            continue
        fig.add_shape(
            type="line", xref="x", yref="y", x0=first_time, x1=last_time,
            y0=float(price), y1=float(price),
            line=dict(color=color, width=1.2, dash="dash"), layer="above",
        )
        fig.add_annotation(
            xref="x", yref="y", x=last_time, y=float(price), xanchor="right", xshift=-6,
            text=f"{prefix} {float(price):,.0f}", showarrow=False,
            font=dict(size=10, color="#ffffff"), bgcolor=color, borderpad=3,
        )


def build_chart(df: pd.DataFrame, fvgs, order_blocks, title: str, threshold: float = 70,
                levels=None, max_candles: int = 600, clean: bool = True,
                signals_df=None, paper_trades_df=None):
    """TradingView-style chart. clean=True (default): candles + everything-model
    overlay (prediction, AI prob per signal, paper-scalper trades, nearest S/R) —
    no SMA/VWAP lines, no FVG/OB drawings, no RSI/score panes."""
    if max_candles and len(df) > max_candles:
        df = df.tail(int(max_candles)).reset_index(drop=True)
    # --- TradingView-style workspace ---
    TV_BG = "#131722"
    TV_GRID = "rgba(42,46,57,0.65)"
    TV_UP, TV_DOWN = "#089981", "#f23645"  # standard filled green / red candles
    fig = go.Figure() if clean else make_subplots(
        rows=3, cols=1, shared_xaxes=True,
        row_heights=[0.70, 0.14, 0.16],
        vertical_spacing=0.02,
    )
    last_time = df["timestamp"].iloc[-1] if len(df) else None
    current_price = float(df["close"].iloc[-1]) if len(df) else 0.0
    if not clean:
        _add_zone_shapes(fig, fvgs, last_time, "rgba(8,153,129,1)", 0.13, 15)
        _add_zone_shapes(fig, order_blocks, last_time, "rgba(155,110,255,1)", 0.11, 10)
        _add_level_shapes(fig, levels, last_time, current_price)
    else:
        _add_key_sr_lines(fig, levels, df["timestamp"].iloc[0] if len(df) else None,
                          last_time, current_price)

    # day separator lines (TradingView shows a subtle line at each day change)
    if len(df):
        seen_days = set()
        for ts in df["timestamp"]:
            d = ts.date()
            if d not in seen_days:
                if seen_days:
                    fig.add_shape(
                        type="line", xref="x", yref="y", x0=ts, x1=ts,
                        y0=df["low"].min(), y1=df["high"].max(),
                        line=dict(color="#2a2e39", width=1),
                        **({} if clean else {"row": 1, "col": 1}),
                    )
                seen_days.add(d)

    fig.add_trace(
        go.Candlestick(
            x=df["timestamp"], open=df["open"], high=df["high"], low=df["low"], close=df["close"],
            name="candles", increasing_line_color=TV_UP, decreasing_line_color=TV_DOWN,
            increasing_fillcolor=TV_UP, decreasing_fillcolor=TV_DOWN,
            whiskerwidth=0.2, increasing_line_width=1, decreasing_line_width=1,
            hovertemplate="O %{open:,.2f}<br>H %{high:,.2f}<br>L %{low:,.2f}<br>C %{close:,.2f}<extra></extra>",
        ),
        **({} if clean else {"row": 1, "col": 1}),
    )
    for col, name, color, dash in [
        ("sma_9", "SMA 9", "#f5b84d", None),
        ("sma_21", "SMA 21", "#4fc3f7", None),
        ("sma_50", "SMA 50", "#c586e8", None),
        ("vwap", "VWAP", "#ffe45e", "dash"),
    ]:
        if not clean and col in df:
            fig.add_trace(
                go.Scatter(x=df["timestamp"], y=df[col], name=name, mode="lines",
                           line=dict(color=color, width=1.1, dash=dash)),
                row=1, col=1,
            )

    for col, name, symbol, color in [
        ("swing_high_event", "swing high", "triangle-down", "#f23645"),
        ("swing_low_event", "swing low", "triangle-up", "#2ebd85"),
    ]:
        if not clean and col in df:
            m = df[col].notna()
            if m.any():
                fig.add_trace(
                    go.Scatter(x=df.loc[m, "timestamp"], y=df.loc[m, col], name=name, mode="markers",
                               marker=dict(symbol=symbol, size=7, color=color, opacity=0.8)),
                    row=1, col=1,
                )

    if "signal" in df:
        for direction, symbol, color in [("CE", "triangle-up", "#00e676"), ("PE", "triangle-down", "#ff1744")]:
            m = df["signal"] == direction
            if m.any():
                y = (df.loc[m, "low"] * 0.998) if direction == "CE" else (df.loc[m, "high"] * 1.002)
                fig.add_trace(
                    go.Scatter(x=df.loc[m, "timestamp"], y=y, name=f"signal {direction}",
                               mode="markers", marker=dict(symbol=symbol, size=11, color=color,
                                                             line=dict(color="white", width=1))),
                    **({} if clean else {"row": 1, "col": 1}),
                )

    # --- everything on the chart: AI prob per signal + paper-scalper trades ---
    if clean and len(df):
        first_t, last_t = df["timestamp"].iloc[0], df["timestamp"].iloc[-1]
        if signals_df is not None and len(signals_df) and "timestamp" in signals_df:
            sig_w = signals_df[(signals_df["timestamp"] >= first_t) & (signals_df["timestamp"] <= last_t)].tail(10)
            for _, s in sig_w.iterrows():
                rows = df[df["timestamp"] == s["timestamp"]]
                if not len(rows):
                    continue
                r = rows.iloc[0]
                prob = s.get("ai_target_prob", np.nan)
                label = f"{s['direction']} {float(prob):.0%}" if pd.notna(prob) else f"{s['direction']}"
                if s["direction"] == "CE":
                    y_pos, y_anchor, bg = float(r["low"]) * 0.997, "top", "#089981"
                else:
                    y_pos, y_anchor, bg = float(r["high"]) * 1.003, "bottom", "#f23645"
                fig.add_annotation(
                    xref="x", yref="y", x=s["timestamp"], y=y_pos, xanchor="center", yanchor=y_anchor,
                    text=label, showarrow=False, font=dict(size=9, color="#ffffff"),
                    bgcolor=bg, borderpad=2,
                )
        if paper_trades_df is not None and len(paper_trades_df) and "timestamp" in paper_trades_df:
            tr_w = paper_trades_df[(paper_trades_df["timestamp"] >= first_t) & (paper_trades_df["timestamp"] <= last_t)].tail(10)
            if len(tr_w):
                for _, tr in tr_w.iterrows():
                    fig.add_shape(
                        type="line", xref="x", yref="y", x0=tr["timestamp"], x1=tr["exit_time"],
                        y0=float(tr["entry_spot"]), y1=float(tr["exit_price"]),
                        line=dict(color="#9ec5ff", width=1, dash="dot"), layer="above",
                    )
                fig.add_trace(
                    go.Scatter(x=tr_w["timestamp"], y=tr_w["entry_spot"], mode="markers", name="scalp entry",
                               marker=dict(symbol="square", size=8, color="#2962ff", line=dict(color="white", width=1)))
                )
                fig.add_trace(
                    go.Scatter(x=tr_w["exit_time"], y=tr_w["exit_price"], mode="markers", name="scalp exit",
                               marker=dict(symbol="x", size=10,
                                           color=["#00e676" if p > 0 else "#ff1744" for p in tr_w["points"]],
                                           line=dict(color="white", width=1)))
                )

    if not clean and "rsi" in df:
        fig.add_trace(go.Scatter(x=df["timestamp"], y=df["rsi"], name="RSI", mode="lines",
                                 line=dict(color="#c586e8", width=1.3)), row=2, col=1)
        fig.add_hline(y=50, line_dash="dash", line_color="gray", row=2, col=1)

    if not clean and "bull_score" in df:
        fig.add_trace(go.Scatter(x=df["timestamp"], y=df["bull_score"], name="bull score",
                                 mode="lines", line=dict(color="#00e676", width=1.4)), row=3, col=1)
        fig.add_trace(go.Scatter(x=df["timestamp"], y=df["bear_score"], name="bear score",
                                 mode="lines", line=dict(color="#ff1744", width=1.4)), row=3, col=1)
        fig.add_trace(go.Scatter(x=[df["timestamp"].iloc[0], df["timestamp"].iloc[-1]],
                                 y=[threshold, threshold], name=f"signal line {int(threshold)}",
                                 mode="lines", line=dict(color="white", width=1, dash="dot")),
                        row=3, col=1)

    # --- TradingView chrome: last-price line, watermark, OHLC legend, pane labels ---
    symbol_label = title.split("—")[0].strip()
    last_up = True
    ohlc_text = symbol_label
    if len(df):
        lr = df.iloc[-1]
        last_up = float(lr["close"]) >= float(lr["open"])
        pct = ((float(lr["close"]) - float(lr["open"])) / float(lr["open"]) * 100) if float(lr["open"]) else 0.0
        ohlc_text = (
            f"<b>{symbol_label}</b> &nbsp; O {float(lr['open']):,.2f} &nbsp; H {float(lr['high']):,.2f}"
            f" &nbsp; L {float(lr['low']):,.2f} &nbsp; C {float(lr['close']):,.2f} &nbsp; {pct:+.2f}%"
        )
        last_color = TV_UP if last_up else TV_DOWN
        fig.add_shape(
            type="line", xref="x", yref="y", x0=df["timestamp"].iloc[0], x1=last_time,
            y0=current_price, y1=current_price,
            line=dict(color=last_color, width=1, dash="dash"), layer="above",
            **({} if clean else {"row": 1, "col": 1}),
        )
    else:
        last_color = "#9598a1"

    # --- the one thing the user wants: current BUY/SELL prediction ---
    pred_text, pred_bg = "", "#2a2e39"
    if clean and len(df) and "bull_score" in df and "bear_score" in df:
        bull_last = float(df["bull_score"].iloc[-1])
        bear_last = float(df["bear_score"].iloc[-1])
        bias_last = int(df["bias_lean"].iloc[-1]) if "bias_lean" in df else 0
        if bull_last >= threshold and (bull_last - bear_last) >= 15 and bias_last >= 0:
            pred_text = f"<b>BUY CE ▲ {bull_last:.0f}</b><br>Bull {bull_last:.0f} vs Bear {bear_last:.0f}"
            pred_bg = "#089981"
        elif bear_last >= threshold and (bear_last - bull_last) >= 15 and bias_last <= 0:
            pred_text = f"<b>BUY PE ▼ {bear_last:.0f}</b><br>Bear {bear_last:.0f} vs Bull {bull_last:.0f}"
            pred_bg = "#f23645"
        else:
            pred_text = f"<b>NO TRADE · WAIT</b><br>Bull {bull_last:.0f} vs Bear {bear_last:.0f}"
            pred_bg = "#2a2e39"

    # everything-on-chart box: add latest AI probability + last scalper paper trade
    if clean and pred_text:
        extra: list[str] = []
        if signals_df is not None and len(signals_df):
            ls = signals_df.iloc[-1]
            _prob = ls.get("ai_target_prob", np.nan)
            extra.append(f"AI LightGBM {ls.get('direction', '')} {float(_prob):.0%}" if pd.notna(_prob)
                         else f"AI LightGBM {ls.get('direction', '')} —")
        if paper_trades_df is not None and len(paper_trades_df):
            lt = paper_trades_df.sort_values("timestamp").iloc[-1]
            extra.append(f"Scalper {lt.get('direction', '')} {float(lt.get('points', 0)):+.1f} pts · {lt.get('outcome', '')}")
        else:
            extra.append("Scalper: FLAT (paper)")
        if extra:
            pred_text += "<br>" + "<br>".join(extra)

    existing = list(fig.layout.annotations or [])
    tv_annotations = [
        dict(xref="paper", yref="paper", x=0.005, y=0.995, xanchor="left", yanchor="top",
             text=ohlc_text, showarrow=False, font=dict(size=11, color="#d1d4dc"),
             bgcolor="rgba(19,23,34,0.72)", borderpad=5),
        dict(xref="paper", yref="paper", x=0.5, y=0.60, xanchor="center", yanchor="middle",
             text=symbol_label.split()[0] if symbol_label else "", showarrow=False,
             font=dict(size=68, color="rgba(255,255,255,0.045)")),
    ]
    if pred_text:
        tv_annotations.append(
            dict(xref="paper", yref="paper", x=0.99, y=0.995, xanchor="right", yanchor="top",
                 text=pred_text, showarrow=False, align="center",
                 font=dict(size=12, color="#ffffff"), bgcolor=pred_bg, borderpad=8)
        )
    if len(df):
        tv_annotations += [
            dict(xref="x", yref="y", x=last_time, y=current_price, xanchor="left", xshift=8,
                 text=f"{current_price:,.2f}", showarrow=False,
                 font=dict(size=11, color="#ffffff"), bgcolor=last_color, borderpad=4),
        ]

    fig.update_layout(
        template="plotly_dark",
        height=560 if clean else 980,  # horizontal landscape flow (not tall/vertical)
        paper_bgcolor=TV_BG,
        plot_bgcolor=TV_BG,
        font=dict(family="Trebuchet MS, Arial, sans-serif", size=12, color="#d1d4dc"),
        margin=dict(l=10, r=115, t=42, b=30),
        showlegend=False,
        hovermode="x",
        hoverlabel=dict(bgcolor="#2a2e39", font_color="#d1d4dc", bordercolor="#2a2e39", font_size=11),
        xaxis=dict(
            rangeslider=dict(visible=False), showgrid=True, gridcolor=TV_GRID, zeroline=False,
            # TradingView compresses off-hours: hide weekends + 15:30-09:15 overnight gap
            rangebreaks=[
                dict(bounds=["sat", "sun"]),
                dict(bounds=[15.5, 9.25], pattern="hour"),
            ],
        ),
        annotations=existing + tv_annotations,
    )
    fig.update_xaxes(tickformat="%d %b %H:%M", tickfont=dict(size=10, color="#9598a1"),
                     showgrid=True, gridcolor=TV_GRID, zeroline=False, showline=False)
    fig.update_yaxes(side="right", tickfont=dict(size=10, color="#d1d4dc"),
                     showgrid=True, gridcolor=TV_GRID, zeroline=False, showline=False)
    if not clean:
        fig.update_yaxes(row=2, col=1, range=[0, 100])
        fig.update_yaxes(row=3, col=1, range=[0, 105])
    return fig


def build_3d_scanner_fig(matrix_df: pd.DataFrame):
    """3D terrain: X=timeframe, Y=instrument, Z=expectancy (pts/trade)."""
    fig = go.Figure()
    if matrix_df is None or len(matrix_df) == 0:
        fig.update_layout(title="3D Scanner — no data", template="plotly_dark", paper_bgcolor=BG)
        fig.update_layout(height=520)
        return fig
    instruments = list(dict.fromkeys(matrix_df["instrument"].astype(str)))
    tfs = sorted(matrix_df["timeframe_minutes"].astype(int).unique())
    z = pd.DataFrame(0.0, index=instruments, columns=tfs)
    cd = [["" for _ in tfs] for _ in instruments]
    for _, r in matrix_df.iterrows():
        inst, tf = str(r["instrument"]), int(r["timeframe_minutes"])
        z.loc[inst, tf] = float(r.get("expectancy_points", 0) or 0)
        cd[instruments.index(inst)][tfs.index(tf)] = (
            f"{inst} {tf}m<br>Trades: {int(r.get('trades', 0))}<br>"
            f"Exp: {float(r.get('expectancy_points', 0)):.2f} pts<br>"
            f"Target: {float(r.get('target_rate_pct', 0)):.0f}%"
        )
    fig.add_trace(
        go.Surface(
            z=z.to_numpy(dtype=float), x=tfs, y=instruments,
            customdata=cd,
            colorscale=[[0, "#f23645"], [0.5, "#39445c"], [1, "#2ebd85"]],
            cmin=-max(5.0, float(abs(z.to_numpy()).max())),
            cmax=max(5.0, float(abs(z.to_numpy()).max())),
            hovertemplate="%{customdata}<extra></extra>",
            contours=dict(z=dict(highlight=False)),
            lighting=dict(ambient=0.55, diffuse=0.8, specular=0.25, roughness=0.65),
        )
    )
    fig.update_layout(
        title=dict(text="3D Scanner Terrain — expectancy by instrument × timeframe (drag to rotate)",
                   font=dict(size=16, color="#e8eef7")),
        template="plotly_dark", paper_bgcolor=BG, height=580,
        font=dict(color="#c9d4e3", size=11),
        margin=dict(l=10, r=10, t=60, b=10),
        scene=dict(
            xaxis=dict(title="timeframe (min)", backgroundcolor="#11161f", gridcolor="#33415e", zerolinecolor="#33415e"),
            yaxis=dict(title="instrument", backgroundcolor="#11161f", gridcolor="#33415e", zerolinecolor="#33415e"),
            zaxis=dict(title="expectancy pts/trade", backgroundcolor="#11161f", gridcolor="#33415e", zerolinecolor="#5a6c8d"),
            camera=dict(eye=dict(x=1.6, y=-1.6, z=0.95)),
        ),
        coloraxis_colorbar=dict(title="pts"),
    )
    return fig


def _num(value, dec=2):
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return "—"
        return f"{float(value):.{dec}f}"
    except Exception:
        return html.escape(str(value))


def _fmt_time(value):
    try:
        return pd.Timestamp(value).strftime("%d %b %H:%M")
    except Exception:
        return html.escape(str(value))


def _kpi_cards(matrix_df, signals_df) -> str:
    best_label = best_sub = exp_label = exp_sub = "—"
    exp_raw = None
    if matrix_df is not None and len(matrix_df):
        eligible = matrix_df[matrix_df["trades"] >= 5] if "trades" in matrix_df else matrix_df
        row = eligible.iloc[0] if len(eligible) else matrix_df.iloc[0]
        best_label = f"{row.get('instrument', '')} {int(row.get('timeframe_minutes', 0))}m"
        best_sub = f"bias {int(row.get('bias_timeframe_minutes', 0))}m · spot-proxy"
        exp_raw = float(row.get("expectancy_points", 0) or 0)
        exp_label = f"{exp_raw:.2f} pts"
        exp_sub = f"total {_num(row.get('total_points'))} pts · {_num(row.get('target_rate_pct'), 0)}% target"
    total_signals = len(signals_df) if signals_df is not None else 0
    combos = len(matrix_df) if matrix_df is not None else 0
    instruments = matrix_df["instrument"].nunique() if matrix_df is not None and "instrument" in matrix_df else 0
    cards = [
        ("Best combo", best_label, best_sub, None),
        ("Expectancy", exp_label, exp_sub, exp_raw),
        ("Total signals", str(total_signals), "CE / PE across all combos", total_signals),
        ("Scanner coverage", f"{instruments} × TF", f"{combos} combos scanned", None),
    ]
    parts = []
    for label, value, sub, count in cards:
        attr = f' data-count="{count}"' if count is not None else ""
        parts.append(
            f'<div class="kpi"><div class="kpi-label">{html.escape(label)}</div>'
            f'<div class="kpi-value"{attr}>{html.escape(str(value))}</div>'
            f'<div class="kpi-sub">{html.escape(str(sub))}</div></div>'
        )
    return '<div class="kpis">' + "".join(parts) + "</div>"


def _levels_panel(best_levels) -> str:
    if not best_levels:
        return "<p class='muted'>No AI levels for the best combo in this run.</p>"
    levels, summary = best_levels
    current = summary.get("current_price")
    sup, res = summary.get("nearest_support"), summary.get("nearest_resistance")

    def card(title, lv, sign):
        if not lv:
            return f'<div class="mini"><div class="kpi-label">{title}</div><div class="kpi-value-sm muted">—</div></div>'
        price = lv["bottom"] if title.startswith("Nearest Support") else lv["top"]
        dist = (current - price) if sign > 0 else (price - current)
        return (
            f'<div class="mini"><div class="kpi-label">{title}</div>'
            f'<div class="kpi-value-sm">{_num(price)}</div>'
            f'<div class="kpi-sub">{html.escape(str(lv["label"]))} · {_num(dist)} pts away</div></div>'
        )

    cards = (
        card("Nearest Support", sup, +1)
        + f'<div class="mini"><div class="kpi-label">Current Price</div><div class="kpi-value-sm">{_num(current)}</div>'
          f'<div class="kpi-sub">ATR ref {_num(summary.get("atr_ref"))} pts</div></div>'
        + card("Nearest Resistance", res, -1)
    )

    def dist_to(lv):
        if lv["bottom"] <= current <= lv["top"]:
            return 0.0
        return min(abs(current - lv["top"]), abs(current - lv["bottom"]))

    near = sorted(levels, key=dist_to)[:8]
    rows = []
    for lv in near:
        pill_cls = {"resistance": "lv-res", "support": "lv-sup"}.get(lv["level_type"], "lv-neu")
        rows.append(
            "<tr>"
            f"<td><span class='pill {pill_cls}'>{html.escape(str(lv['level_type']).upper())}</span></td>"
            f"<td>{html.escape(str(lv['label']))}</td>"
            f"<td>{_num(lv['bottom'])} – {_num(lv['top'])}</td>"
            f"<td>{int(lv.get('touches', 1))}</td>"
            f"<td>{_num(dist_to(lv))}</td>"
            "</tr>"
        )
    table = (
        "<table class='tbl'><thead><tr><th>Type</th><th>Level</th><th>Zone / Price</th>"
        "<th>Touches</th><th>Distance pts</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )
    return f'<div class="minis">{cards}</div>' + table


def _paper_panel(paper_summary, paper_trades_df) -> str:
    if not paper_summary or not paper_summary.get("trades"):
        return "<p class='muted'>No closed paper trades in this run.</p>"
    cards = [
        ("Paper trades", str(paper_summary.get("trades", 0))),
        ("Expectancy", f"{_num(paper_summary.get('expectancy_points'))} pts"),
        ("Total points", _num(paper_summary.get("total_points"))),
        ("Target rate", f"{_num(paper_summary.get('target_rate_pct'), 0)}%"),
        ("Max drawdown", f"{_num(paper_summary.get('max_drawdown_points'))} pts"),
    ]
    cards_html = "".join(
        f'<div class="mini"><div class="kpi-label">{html.escape(k)}</div><div class="kpi-value-sm">{html.escape(str(v))}</div></div>'
        for k, v in cards
    )
    rows = []
    recent = paper_trades_df.sort_values("timestamp").tail(10) if paper_trades_df is not None and len(paper_trades_df) else []
    for _, r in recent.iterrows():
        direction = str(r.get("direction", ""))
        pill = "dir-ce" if direction == "CE" else "dir-pe"
        pts_cls = "pos" if float(r.get("points", 0)) > 0 else "neg"
        rows.append(
            "<tr>"
            f"<td>{_fmt_time(r.get('timestamp'))}</td>"
            f"<td><b>{html.escape(str(r.get('instrument', '')))}</b> {int(r.get('timeframe_minutes', 0))}m</td>"
            f"<td><span class='pill {pill}'>{html.escape(direction)}</span></td>"
            f"<td>{_num(r.get('entry_spot'))}</td>"
            f"<td>{_num(r.get('atm_strike'), 0)}</td>"
            f"<td>{html.escape(str(r.get('outcome', '')))}</td>"
            f"<td class='{pts_cls}'><b>{_num(r.get('points'))}</b></td>"
            f"<td>{_num(r.get('ai_target_prob'), 2) if pd.notna(r.get('ai_target_prob')) else '—'}</td>"
            "</tr>"
        )
    table = (
        "<table class='tbl'><thead><tr><th>Entry</th><th>Instrument</th><th>Call</th><th>Spot</th>"
        "<th>ATM</th><th>Exit</th><th>Points</th><th>AI prob</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table>"
    )
    return f'<div class="minis">{cards_html}</div>' + table


def _institutional_panel(institutional_df, fii_dii_df) -> str:
    parts = []
    # --- Option-chain positioning (live Fyers) ---
    parts.append("<h3 style='color:#9ec5ff;margin:6px 0 10px'>Option-chain positioning (live Fyers)</h3>")
    if institutional_df is not None and len(institutional_df):
        rows = []
        for _, r in institutional_df.iterrows():
            pcr = r.get("pcr_oi")
            pcr_cls = "pos" if pd.notna(pcr) and float(pcr) > 1 else "neg" if pd.notna(pcr) and float(pcr) < 1 else ""
            rows.append(
                "<tr>"
                f"<td><b>{html.escape(str(r.get('instrument', '')))}</b></td>"
                f"<td>{_num(r.get('spot'))}</td>"
                f"<td>{_num(r.get('india_vix'))}</td>"
                f"<td class='{pcr_cls}'><b>{_num(pcr)}</b></td>"
                f"<td>{_num(r.get('pcr_volume'))}</td>"
                f"<td>{_num(r.get('max_pain'), 0)}</td>"
                f"<td class='pos'>{_num(r.get('support_oi_strike'), 0)}</td>"
                f"<td class='neg'>{_num(r.get('resistance_oi_strike'), 0)}</td>"
                "</tr>"
            )
        parts.append(
            "<table class='tbl'><thead><tr><th>Instrument</th><th>Spot</th><th>India VIX</th>"
            "<th>PCR (OI)</th><th>PCR (Vol)</th><th>Max Pain</th><th>OI Support</th><th>OI Resistance</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
            "<p class='muted'>PCR &gt; 1 = more put OI (puts written = commonly watched support); &lt; 1 = more call OI (resistance). "
            "Highest PE-OI strike = OI support, highest CE-OI strike = OI resistance. Data, not a signal.</p>"
        )
    else:
        parts.append(
            "<p class='muted'>Loads in <b>live mode</b> from the Fyers option chain (PCR, Max Pain, India VIX, OI strikes). "
            "Demo mode has no option-chain data.</p>"
        )
    # --- FII / DII daily flows (NSE) ---
    parts.append("<h3 style='color:#9ec5ff;margin:18px 0 10px'>FII / DII daily flows (NSE, ₹ crore)</h3>")
    if fii_dii_df is not None and len(fii_dii_df) and "date" in fii_dii_df:
        rows = []
        latest = fii_dii_df.sort_values("date").tail(10).iloc[::-1]
        for _, r in latest.iterrows():
            try:
                date_s = pd.Timestamp(r.get("date")).strftime("%d %b %Y")
            except Exception:
                date_s = html.escape(str(r.get("date", "")))
            net = r.get("net_cr")
            net_cls = "pos" if pd.notna(net) and float(net) > 0 else "neg" if pd.notna(net) and float(net) < 0 else ""
            rows.append(
                "<tr>"
                f"<td>{date_s}</td>"
                f"<td><b>{html.escape(str(r.get('category', '')))}</b></td>"
                f"<td>{_num(r.get('buy_cr'))}</td>"
                f"<td>{_num(r.get('sell_cr'))}</td>"
                f"<td class='{net_cls}'><b>{_num(net)}</b></td>"
                "</tr>"
            )
        parts.append(
            "<table class='tbl'><thead><tr><th>Date</th><th>Category</th><th>Buy</th><th>Sell</th><th>Net</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
            "<p class='muted'>Published by NSE after market hours (previous session). Positive net = net buying.</p>"
        )
    else:
        parts.append(
            "<p class='muted'>Not loaded. In live mode it auto-fetches from NSE; or place <b>data/fii_dii.csv</b> "
            "(see data/fii_dii.csv.example). Fyers API does not provide FII/DII.</p>"
        )
    return "".join(parts)


def _ai_panel(ai_df) -> str:
    if ai_df is None or len(ai_df) == 0:
        return "<p class='muted'>AI model metrics appear here after a run (LightGBM, walk-forward).</p>"
    rows = []
    for _, r in ai_df.iterrows():
        auc = r.get("test_auc")
        auc_cls = "pos" if pd.notna(auc) and float(auc) > 0.55 else "neg" if pd.notna(auc) and float(auc) < 0.50 else ""
        status = str(r.get("ai_status", "—"))
        status_cls = "pos" if status.startswith("trained") else "muted"
        rows.append(
            "<tr>"
            f"<td><b>{html.escape(str(r.get('instrument', '')))}</b> "
            f"<span class='tf'>{int(r.get('timeframe_minutes', 0))}m</span></td>"
            f"<td class='{status_cls}'>{html.escape(status)}</td>"
            f"<td>{int(r.get('folds', 0) or 0)}</td>"
            f"<td>{int(r.get('test_rows', 0) or 0)}</td>"
            f"<td>{_num(r.get('test_accuracy'))}</td>"
            f"<td class='{auc_cls}'><b>{_num(auc)}</b></td>"
            f"<td>{_num(r.get('test_positive_rate'))}</td>"
            "</tr>"
        )
    return (
        "<table class='tbl'><thead><tr><th>Instrument · TF</th><th>Model status</th><th>Folds</th>"
        "<th>Test rows</th><th>Accuracy</th><th>AUC</th><th>Base rate</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table>"
        "<p class='muted'>LightGBM meta-model, expanding walk-forward folds with purged training + isotonic calibration. "
        "AUC 0.50 = chance (expected on synthetic demo data). Full metrics in ai_metrics.csv.</p>"
    )


def _scanner_panel(matrix_df) -> str:
    if matrix_df is None or len(matrix_df) == 0:
        return "<p class='muted'>No scanner rows.</p>"
    rows = []
    for rank, (_, r) in enumerate(matrix_df.head(10).iterrows(), start=1):
        exp = float(r.get("expectancy_points", 0) or 0)
        exp_cls = "pos" if exp > 0 else "neg" if exp < 0 else ""
        rows.append(
            "<tr>"
            f"<td class='muted'>{rank}</td>"
            f"<td><b>{html.escape(str(r.get('instrument', '')))}</b> "
            f"<span class='tf'>{int(r.get('timeframe_minutes', 0))}m</span></td>"
            f"<td>{int(r.get('bias_timeframe_minutes', 0))}m</td>"
            f"<td>{int(r.get('trades', 0))}</td>"
            f"<td>{_num(r.get('target_rate_pct'), 0)}%</td>"
            f"<td class='{exp_cls}'><b>{_num(exp)}</b></td>"
            f"<td class='{exp_cls}'>{_num(r.get('total_points'))}</td>"
            f"<td>{_num(r.get('max_drawdown_points'))}</td>"
            "</tr>"
        )
    return (
        "<table class='tbl'><thead><tr>"
        "<th>#</th><th>Instrument · TF</th><th>Bias</th><th>Trades</th>"
        "<th>Target%</th><th>Expectancy</th><th>Total pts</th><th>Max DD</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
        "<p class='muted'>Top 10 only (full grid in scanner.csv). Expectancy = underlying spot points/trade.</p>"
    )


def _signals_panel(signals_df) -> str:
    if signals_df is None or len(signals_df) == 0:
        return "<p class='muted'>No signals in this run.</p>"
    df = signals_df.copy()
    df["_win"] = [r["bull_score"] if r["direction"] == "CE" else r["bear_score"]
                  for _, r in df.iterrows()]
    top = df.sort_values("_win", ascending=False).head(10)
    rows = []
    for _, r in top.iterrows():
        direction = str(r.get("direction", ""))
        pill = "dir-ce" if direction == "CE" else "dir-pe"
        label = "BUY CE" if direction == "CE" else "BUY PE" if direction == "PE" else direction
        reasons = str(r.get("reasons", ""))
        short = reasons if len(reasons) <= 90 else reasons[:87] + "…"
        ai = _num(r.get("ai_target_prob"), 2) if "ai_target_prob" in r and pd.notna(r.get("ai_target_prob")) else "—"
        rows.append(
            "<tr>"
            f"<td>{_fmt_time(r.get('timestamp'))}</td>"
            f"<td><b>{html.escape(str(r.get('instrument', '')))}</b> "
            f"<span class='tf'>{int(r.get('timeframe_minutes', 0))}m</span></td>"
            f"<td><span class='pill {pill}'>{html.escape(label)}</span></td>"
            f"<td>{_num(r.get('spot'))}</td>"
            f"<td>{_num(r.get('atm_strike'), 0)}</td>"
            f"<td><b>{_num(r.get('_win'), 0)}</b></td>"
            f"<td>{ai}</td>"
            f"<td>{_num(r.get('sl_spot_points'))}</td>"
            f"<td>{_num(r.get('target_spot_points'))}</td>"
            f"<td class='why' title=\"{html.escape(reasons, quote=True)}\">{html.escape(short)}</td>"
            "</tr>"
        )
    return (
        "<table class='tbl'><thead><tr>"
        "<th>Time</th><th>Instrument</th><th>Call</th><th>Spot</th><th>ATM</th>"
        "<th>Score</th><th>AI prob</th><th>SL pts</th><th>Target pts</th><th>Why</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
        "<p class='muted'>Strongest 10 signals. AI prob is out-of-sample model estimate (test segment only). Full list in signals.csv.</p>"
    )


_CSS = """
:root{--bg:#05060a;--panel:#0a0d14;--ink:#e8eef7;--muted:#8b9bb0;
 --line:rgba(255,255,255,.09);--acid:#c8ff4d;--cyan:#5ee7ff;--up:#0bda8a;--down:#ff3d68;
 --mono:"Cascadia Mono",Consolas,"Courier New",monospace}
*{box-sizing:border-box}
html{scrollbar-color:#26303f #05060a}
::-webkit-scrollbar{height:9px;width:9px}
::-webkit-scrollbar-track{background:#05060a}
::-webkit-scrollbar-thumb{background:#26303f;border-radius:9px}
::-webkit-scrollbar-thumb:hover{background:#3a4a60}
body{background:
 radial-gradient(1100px 520px at 12% -8%,rgba(94,231,255,.10),transparent 60%),
 radial-gradient(900px 480px at 92% -6%,rgba(200,255,77,.07),transparent 55%),
 radial-gradient(800px 600px at 50% 110%,rgba(255,61,104,.05),transparent 60%),
 #05060a;
 color:var(--ink);font-family:"Segoe UI Variable Text",Inter,"Segoe UI",Arial,sans-serif;
 margin:0;padding:22px 18px 44px;background-attachment:fixed}
body::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
 background-image:linear-gradient(rgba(255,255,255,.022) 1px,transparent 1px),
 linear-gradient(90deg,rgba(255,255,255,.022) 1px,transparent 1px);
 background-size:56px 56px;
 -webkit-mask-image:radial-gradient(ellipse at 50% 0%,#000 0%,transparent 72%);
 mask-image:radial-gradient(ellipse at 50% 0%,#000 0%,transparent 72%)}
.wrap{max-width:1720px;margin:0 auto;position:relative;z-index:1;counter-reset:panel}
header{margin:4px 0 18px;padding-bottom:20px;border-bottom:1px solid var(--line);position:relative}
.kicker{font:600 10.5px/1 var(--mono);letter-spacing:.32em;text-transform:uppercase;color:var(--acid);margin-bottom:16px}
h1{margin:0;font-size:clamp(36px,4.4vw,66px);line-height:.94;letter-spacing:-.035em;font-weight:800;text-transform:uppercase}
h1 em{font-style:normal;color:transparent;-webkit-text-stroke:1px rgba(232,238,247,.5)}
.sub{color:var(--muted);font-size:12.5px;line-height:1.65;max-width:920px;margin-top:15px;font-family:var(--mono)}
.badge{display:inline-flex;align-items:center;gap:8px;background:transparent;color:var(--ink);
 border:1px solid var(--line);border-radius:2px;padding:7px 12px;
 font:600 9.5px/1 var(--mono);letter-spacing:.16em;text-transform:uppercase;margin:14px 8px 0 0}
.badge::before{content:"";width:6px;height:6px;background:var(--acid);border-radius:50%;box-shadow:0 0 10px var(--acid)}
.badge.alert::before{background:var(--down);box-shadow:0 0 10px var(--down)}
.badge.clock::before{background:var(--cyan);box-shadow:0 0 10px var(--cyan)}
#ist-clock{color:var(--cyan);font-weight:700;font-variant-numeric:tabular-nums}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:22px 0 4px}
.kpi{position:relative;padding:18px 18px 16px;
 background:linear-gradient(160deg,rgba(255,255,255,.05),rgba(255,255,255,.012) 60%);
 border:1px solid var(--line);
 clip-path:polygon(0 0,calc(100% - 16px) 0,100% 16px,100% 100%,16px 100%,0 calc(100% - 16px));
 transition:transform .25s cubic-bezier(.2,.7,.2,1),border-color .25s}
.kpi:hover{transform:translateY(-3px);border-color:rgba(200,255,77,.35)}
.kpi::after{content:"";position:absolute;top:0;right:0;width:16px;height:16px;
 background:linear-gradient(225deg,transparent 50%,rgba(200,255,77,.55) 50%)}
.kpi-label{font:600 9.5px/1 var(--mono);letter-spacing:.2em;text-transform:uppercase;color:var(--muted)}
.kpi-value{font-size:clamp(22px,2vw,30px);font-weight:800;letter-spacing:-.02em;margin:10px 0 4px;
 font-variant-numeric:tabular-nums}
.kpi-sub{font-size:11px;color:var(--muted);font-family:var(--mono)}
.minis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin:12px 0 16px}
.mini{background:rgba(255,255,255,.025);border:1px solid var(--line);border-radius:2px;padding:12px 14px}
.kpi-value-sm{font-size:20px;font-weight:800;margin:8px 0 3px;font-variant-numeric:tabular-nums}
.panel{position:relative;background:linear-gradient(180deg,rgba(255,255,255,.032),rgba(255,255,255,.008) 40%),var(--panel);
 border:1px solid var(--line);padding:20px 20px 16px;margin-top:14px;counter-increment:panel;overflow-x:auto;
 clip-path:polygon(0 0,calc(100% - 20px) 0,100% 20px,100% 100%,20px 100%,0 calc(100% - 20px))}
.panel h2{margin:0 0 6px;font:700 12px/1.3 var(--mono);letter-spacing:.22em;text-transform:uppercase;
 color:var(--ink);border:0;padding:0;display:flex;align-items:center;gap:12px}
.panel h2::before{content:counter(panel,decimal-leading-zero);color:var(--acid);letter-spacing:.08em}
.panel h2::after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--line),transparent)}
.panel h3{font:700 11px/1.3 var(--mono);letter-spacing:.18em;text-transform:uppercase;color:var(--cyan)}
.panel .hint{color:var(--muted);font:400 11px/1.6 var(--mono);margin:8px 0 14px}
.tv-panel{padding:12px}
.tv-panel h2{padding:8px 8px 0}
.tbl{border-collapse:collapse;width:100%;font-size:12px;min-width:720px;font-variant-numeric:tabular-nums}
.tbl th{background:transparent;color:var(--muted);text-align:left;padding:8px 10px;
 border-bottom:1px solid var(--line);font:600 9.5px/1.2 var(--mono);letter-spacing:.18em;text-transform:uppercase}
.tbl td{padding:8px 10px;border-bottom:1px solid rgba(255,255,255,.05);vertical-align:top}
.tbl tr:hover td{background:rgba(200,255,77,.035)}
.tbl tr:last-child td{border-bottom:0}
.muted{color:var(--muted);font-size:11.5px;font-family:var(--mono)}
.pos{color:var(--up)}
.neg{color:var(--down)}
.tf{background:rgba(94,231,255,.08);color:var(--cyan);border:1px solid rgba(94,231,255,.22);
 border-radius:2px;padding:2px 6px;font:600 9.5px/1 var(--mono);letter-spacing:.08em}
.pill{border-radius:2px;padding:4px 9px;font:700 10px/1 var(--mono);letter-spacing:.1em;
 text-transform:uppercase;white-space:nowrap}
.dir-ce{background:rgba(11,218,138,.10);color:#5dffc4;border:1px solid rgba(11,218,138,.4)}
.dir-pe{background:rgba(255,61,104,.10);color:#ff8aa4;border:1px solid rgba(255,61,104,.4)}
.lv-res{background:rgba(255,61,104,.10);color:#ff8aa4;border:1px solid rgba(255,61,104,.4)}
.lv-sup{background:rgba(11,218,138,.10);color:#5dffc4;border:1px solid rgba(11,218,138,.4)}
.lv-neu{background:rgba(94,231,255,.08);color:var(--cyan);border:1px solid rgba(94,231,255,.3)}
.why{color:#aebdd2;max-width:340px}
.charts{list-style:none;padding:0;margin:6px 0 0}
.charts li{display:inline-block;margin:0 8px 10px 0}
.charts a{display:inline-block;background:transparent;border:1px solid var(--line);color:var(--ink);
 text-decoration:none;border-radius:2px;padding:8px 13px;font:600 10px/1 var(--mono);
 letter-spacing:.14em;text-transform:uppercase;
 transition:transform .2s cubic-bezier(.2,.7,.2,1),background .2s,border-color .2s,color .2s}
.charts a:hover{background:rgba(200,255,77,.08);border-color:rgba(200,255,77,.45);color:var(--acid);transform:translateY(-2px)}
details{color:var(--muted);font-size:12px;line-height:1.7;font-family:var(--mono)}
summary{cursor:pointer;color:var(--ink);font-weight:700;letter-spacing:.14em;text-transform:uppercase;font-size:10.5px}
footer{color:#5f7086;font:400 10px/1.6 var(--mono);letter-spacing:.14em;text-transform:uppercase;
 text-align:center;margin-top:24px;padding-top:16px;border-top:1px solid var(--line)}
@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.panel,.kpi,.kpis{animation:rise .5s cubic-bezier(.2,.7,.2,1) both}
.panel:nth-of-type(2){animation-delay:.04s}.panel:nth-of-type(3){animation-delay:.08s}
.panel:nth-of-type(4){animation-delay:.12s}.panel:nth-of-type(5){animation-delay:.16s}
.panel:nth-of-type(6){animation-delay:.2s}.panel:nth-of-type(7){animation-delay:.24s}
.panel:nth-of-type(8){animation-delay:.28s}.panel:nth-of-type(9){animation-delay:.32s}
@media (prefers-reduced-motion: reduce){*{transition:none!important;animation:none!important}}
"""

_JS = """
<script>
(function(){
  var clock=document.getElementById('ist-clock');
  function tick(){ if(clock){ clock.textContent=new Date().toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})+' IST'; } }
  tick(); setInterval(tick,1000);
  document.querySelectorAll('[data-count]').forEach(function(el){
    var target=parseFloat(el.getAttribute('data-count')); if(isNaN(target)) return;
    var dec=(String(target).indexOf('.')>=0)?2:0, t0=null;
    function step(ts){ if(!t0)t0=ts; var p=Math.min((ts-t0)/650,1); var v=target*(1-Math.pow(1-p,3));
      el.textContent=v.toFixed(dec)+(dec?' pts':''); if(p<1)requestAnimationFrame(step); }
    requestAnimationFrame(step);
  });
})();
</script>
"""


def build_dashboard(matrix_df, signals_df, best_fig, output_path: Path, mode_label: str,
                    threshold: float = 70, chart_links_html: str = "",
                    best_levels=None, paper_summary=None, paper_trades_df=None,
                    institutional_df=None, fii_dii_df=None, ai_metrics_df=None) -> Path:
    best_html = (
        best_fig.to_html(include_plotlyjs="cdn", full_html=False, config=dict(displayModeBar=False))
        if best_fig is not None else "<p class='muted'>No chart.</p>"
    )
    surface_html = build_3d_scanner_fig(matrix_df).to_html(
        include_plotlyjs="cdn", full_html=False, config=dict(displayModeBar=False)
    )
    links_html = chart_links_html.replace("<ul>", "<ul class='charts'>", 1) if chart_links_html else ""
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Trading Scalping Dashboard v3</title><style>{_CSS}</style></head>
<body><div class="wrap">
<header>
  <div class="kicker">Indian Derivatives · Fyers · SMA × ICT × Meta-Labeling</div>
  <h1>Option Scalping<br><em>Intelligence</em></h1>
  <div class="sub">Chart-first decision system: structure-mapped ICT context, walk-forward LightGBM
  meta-labels, and paper execution with expected-value gates.
  Green arrow = BUY CE bias · Red arrow = BUY PE bias.</div>
  <span class="badge">{html.escape(mode_label)}</span>
  <span class="badge">Signal score ≥ {int(threshold)}</span>
  <span class="badge alert">Alert / paper mode · No auto orders</span>
  <span class="badge clock" id="ist-clock">--:--:-- IST</span>
</header>

{_kpi_cards(matrix_df, signals_df)}

<section class="panel tv-panel">
  <h2>TradingView Chart / Best Combination</h2>
  <p class="hint">Everything on the chart: candles + BUY/SELL prediction + AI % per signal + paper-scalper entries/exits + nearest Support/Resistance · drag to zoom / pan · hover any candle for OHLC.</p>
  {best_html}
</section>

<section class="panel">
  <h2>Scanner Terrain / 3D</h2>
  <p class="hint">Drag to rotate, scroll to zoom, hover any peak/valley. Height = expectancy (spot points/trade).</p>
  {surface_html}
</section>

<section class="panel">
  <h2>AI Levels / Nearest Support &amp; Resistance</h2>
  <p class="hint">Auto-drawn zones from swing reactions, PDH/PDL, Day Open, ORB, VWAP bands &amp; Equilibrium.</p>
  {_levels_panel(best_levels)}
</section>

<section class="panel">
  <h2>Model Telemetry / LightGBM Walk-Forward</h2>
  <p class="hint">Out-of-fold quality of the meta-model per instrument × timeframe. This is the model behind the AI probability filter.</p>
  {_ai_panel(ai_metrics_df)}
</section>

<section class="panel">
  <h2>Institutional Positioning / PCR · Max Pain · VIX · FII-DII</h2>
  <p class="hint">Where big option writers are positioned + daily FII/DII flows. Chart shows only the nearest Support/Resistance lines.</p>
  {_institutional_panel(institutional_df, fii_dii_df)}
</section>

<section class="panel">
  <h2>Paper Scalper / AI-Filtered Trades</h2>
  <p class="hint">One position at a time per combo: auto entry on signal, exit on SL / Target / trail / time. Paper only.</p>
  {_paper_panel(paper_summary, paper_trades_df)}
</section>

<section class="panel">
  <h2>Scanner Ranking / Instrument × Timeframe</h2>
  {_scanner_panel(matrix_df)}
</section>

<section class="panel">
  <h2>Signal Tape / Strongest Setups</h2>
  {_signals_panel(signals_df)}
</section>

<section class="panel">
  <h2>Combo Charts / Full Grid</h2>
  {links_html if links_html else "<p class='muted'>No per-combo charts.</p>"}
</section>

<section class="panel">
<details>
  <summary>How to read this dashboard &amp; risk note</summary>
  <p><b>Score:</b> SMA trend + VWAP (20) · BOS/structure (20) · FVG/Order-Block tap (25) · liquidity sweep (15) · RSI (10) · Premium/Discount (10).
  <b>AI prob:</b> LightGBM meta-model, expanding walk-forward folds with purged training and isotonic calibration — see ai_metrics.csv.
  <b>AI levels</b> are context/drawing; core signals still come from the score engine.</p>
  <p><b>Backtest here is underlying spot points, not option premium profit</b> — theta, IV, spread and charges are extra.
  Option buying is high-risk. Paper-trade first, confirm manually in Fyers. This dashboard is not financial advice.</p>
</details>
</section>

<footer>Configured in config.yaml · Generated by main.py · UI v3 (3D + AI levels + scalper)</footer>
</div>{_JS}</body></html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(doc, encoding="utf-8")
    return output_path
