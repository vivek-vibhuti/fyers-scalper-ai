# Options Scalping Setup — Fyers (India), SMA + ICT

Alert / paper-trading system for **option-buying scalping**. It scans many
instruments × many timeframes, scores each candle with SMA + ICT factors,
and generates a **CE / PE signal with reasons** plus charts.

> **Safety first:** paper mode is the default. Real orders exist but are
> **triple-locked** (config `orders.enabled: false` by default, `--trade-live`
> flag, and a typed YES confirmation). Backtest numbers here are **underlying
> spot points, not option-premium profit** (theta, IV, bid-ask spread and
> charges are extra). Option buying is high-risk; most retail option buyers
> lose money. This is a decision helper, not financial advice and not a
> profit guarantee.

## Quick start (real Fyers data)

1. Install dependencies:
   ```powershell
   python -m pip install -r requirements.txt
   ```
2. Create a Fyers API app and get today's token (details below):
   ```powershell
   python auth.py --client-id XXXX-100 --secret-key YOUR_SECRET
   ```
3. Run the scanner on real candles:
   ```powershell
   python main.py
   ```
   Then open `outputs\dashboard.html`.

Smaller runs:

```powershell
python main.py --instruments NIFTY,BANKNIFTY --timeframes 5,15
python main.py --instruments NIFTY --timeframes 1 --days 5
```

Real-time streaming (Data Socket, real ticks):
```powershell
python stream.py --instruments NIFTY --seconds 120 --timeframe 5
```

There is **no demo data** in the product: `main.py` and `stream.py` always use
Fyers. (`debug_check.py` uses synthetic candles internally only to self-test the
logic without credentials.)

## Outputs

| File | What it is |
|---|---|
| `outputs/dashboard.html` | Scanner ranking + best-combo chart + strongest signals |
| `outputs/charts/<INSTRUMENT>_<TF>m.html` | Full chart per instrument/timeframe |
| `outputs/signals.csv` | Every CE/PE signal with score, ATM strike suggestion, spot SL/target, reasons |
| `outputs/signals_by_time.csv` | Same signals in time order |
| `outputs/scanner.csv` | All combos ranked by spot-proxy expectancy |
| `outputs/backtest_matrix.csv` | Instrument × timeframe results grid |
| `outputs/backtest_trades.csv` | Trade-by-trade backtest outcomes |
| `outputs/option_chain_atm.csv` | Live mode only: ATM CE/PE symbols from Fyers option chain |

**Do not take all signals at once.** In a full scan the same move can fire
on 1m, 5m and 15m. Pick one entry timeframe per instrument (see below).

## Which instrument/timeframe is "best"?

Run the backtest matrix on **real Fyers candles** (live mode, several weeks),
then read `backtest_matrix.csv`:

- Prefer combos with **many trades** (aim 30–50+ before trusting a combo),
  positive expectancy, and acceptable max drawdown.
- A combo with 2 lucky trades proves nothing — the scanner ranking alone
  is not enough.
- Re-check after costs/premium behaviour in paper trading before any real money.

```powershell
python main.py --live --days 30 --timeframes 1,5,15
```

## Configuration (`config.yaml`)

Everything is configurable — no code edits needed:

- `instruments:` — add/remove freely. Example stock:
  ```yaml
  - name: HDFCBANK
    fyers_symbol: "NSE:HDFCBANK-EQ"
    strike_step: 10
  ```
  Verify `fyers_symbol` and `strike_step` from the Fyers symbol master /
  option chain for that scrip. Defaults cover NIFTY, BANKNIFTY, FINNIFTY,
  MIDCPNIFTY, SENSEX, BANKEX and RELIANCE (example stock).
- `entry_timeframes_minutes:` — e.g. `[1, 3, 5, 15]`. The bias timeframe is
  auto-picked higher (1m→5m bias, 5m→15m, 15m→30m…). Completed bias bars only.
- `strategy.signal_threshold` — raise it (75–80) for fewer, stronger signals;
  lower it (60–65) for more signals.
- `strategy.kill_zones` — India windows `09:15–11:30` and `13:30–15:30`.
- `strategy.sl_atr_mult`, `rr_target`, `cooldown_bars`, `no_entry_after`.

## Fyers API access (how to get it)

1. **Create the app:** log in to https://myaccount.fyers.in → **API** → **Create App**.
   - App name: e.g. `Scalper`
   - Redirect URI: `https://trade.fyers.in/api-login/redirect-uri/index.html` (or any URI you control)
   - Enable **Market Data** permission if you want to place orders too
2. Note your **App ID** (`client_id`, looks like `XC4XXXXM-100`) and **Secret Key**.
3. **Get today's token:**
   ```powershell
   python auth.py --client-id XXXX-100 --secret-key YOUR_SECRET
   ```
   Open the printed URL, log in to Fyers, then paste the `auth_code` from the
   redirect URL. The token is saved to `data\.fyers_token.json` and is used
   automatically by `main.py` and `stream.py`.
   Tokens **expire daily** — rerun `auth.py` each trading day.
4. Alternative (env vars, e.g. for automation):
   ```powershell
   $env:FYERS_CLIENT_ID="YOUR_ID-100"
   $env:FYERS_ACCESS_TOKEN="YOUR_TOKEN"
   ```

Never share your secret key or token. `data\.fyers_token.json` is local only.

Docs: https://fyers.in/api-docs/v3/ · SEBI algo rules apply to real order
placement (we stay paper-only).

## Real-time streaming (`stream.py`, Data Socket)

```powershell
python stream.py --instruments NIFTY,BANKNIFTY --seconds 300 --timeframe 5
```
Subscribes to the Fyers Data Socket (websocket), aggregates ticks into
1-minute candles, merges them with REST history, runs the full
SMA+ICT+LightGBM pipeline and writes `outputs\live\<INSTRUMENT>_<TF>m_live.html`
plus CSVs. No real orders are placed.

## Real orders (off by default)

Real orders need a **trading app**, not a non-trading app:

1. In the API dashboard, activate your **Trading app**: Primary static IP (mandatory),
   Redirect URL, accept terms → **Activate**. Static IP can't be changed for 7 days.
   (Non-trading apps cannot place orders.)
2. Follow SEBI algo-trading rules for automated order placement
   (https://fyers.in/community/t/sebis-new-algo-trading-rules-kick-in-on-april-1-here-is-what-changes-for-you/12267).
3. Get a token with that app (same `auth.py` flow).
4. Set `orders.enabled: true` and your limits in `config.yaml` (`max_trades_per_day`,
   `max_premium_inr`, `premium_sl_pct`, `min_ai_prob`…). Verify `lot_size` per instrument.
5. Preview first (no order sent):
   ```powershell
   python main.py --trade-live --order-dry-run --instruments NIFTY --timeframes 5
   ```
   Then, only when you accept the risk:
   ```powershell
   python main.py --trade-live --yes --instruments NIFTY --timeframes 5
   ```

Every attempt is logged to `outputs\orders_log.csv` (PLACED / SKIPPED / ERROR / DRY_RUN),
and state is kept in `outputs\orders_state.json`. Orders carry broker-side TPSL
(stopLoss/takeProfit premium prices derived from the ATM premium and delta context).
One position at a time; the daily cap and premium cap are hard gates.

## Permission auto mode (`live_auto.py`) — realtime check, your YES before every order

Semi-automatic execution: the algo polls candles, scores the signal
(SMA+ICT) + LightGBM AI probability, picks an **affordable strike**
(nearest to spot whose 1-lot cost fits `--capital`, preferring
|delta| ≥ 0.18), then **stops and asks your permission**. Only on YES
does it send the order (with broker-side TPSL from `orders.py`).
No reply within the timeout = trade skipped. Every attempt is logged.

```powershell
# 1) Dry-run first (signals + prompts, no orders ever sent):
python live_auto.py --dry-run --instruments NIFTY --entry-minutes 5 --capital 5000 --iterations 0

# 2) When a signal fires it writes outputs\live_signal.json and waits.
#    Approve by writing outputs\permission.json (or tell the assistant):
#    {"signal_id": "<id>", "decision": "YES"}

# 3) Live (needs orders.enabled: true + TRADING-app token from auth.py):
python live_auto.py --live --yes --instruments NIFTY --entry-minutes 5 --capital 10000
```

Notes:
- Execution uses the **REST API**, not Fyers MCP — MCP-registered apps are
  rejected for order placement ("Algo orders are not allowed from this app").
  Live mode therefore needs a **trading app** (static IP) token via `auth.py`.
- Discretionary exits (spot back through entry level) also prompt for
  permission; broker TPSL SL/TP always protects in between.
- Test status: picker/permission/executor dry-run unit-tested; full dry-run
  needs a token + market hours.

## How a signal is made (score 0–100, bull vs bear)

| Factor | Points | Simple meaning |
|---|---:|---|
| SMA trend + VWAP | 20 | SMA 9>21>50 and price above VWAP (mirror for PE) |
| Market structure / BOS | 20 | HH/HL trend, or a Break of Structure in that direction |
| FVG / Order Block tap | 25 | Price tags an unmitigated Fair Value Gap or Order Block and rejects |
| Liquidity sweep | 15 | Wick raids a swing high/low then closes back — trap/stop-hunt |
| RSI momentum | 10 | RSI thrust in signal direction |
| Premium/Discount | 10 | Buy bias in discount zone of the day's range; sell bias in premium |

Signal fires only if: winning score ≥ threshold (default 70), it beats the
opposite score by ≥15, the higher-timeframe bias does not oppose it, we are
inside a kill-zone, before `no_entry_after`, and cooldown has passed.

Every signal row shows its `reasons` (e.g.
`SMA 9>21>50; above VWAP; BOS up; Bullish FVG/OB tap`) so you can audit it.

**Option-buying output:** `CE` = buy-call bias, `PE` = buy-put bias on the
underlying move. ATM strike is suggested from the strike step (live ATM
symbol comes from the option chain). Spot SL/target points are **underlying
points for reference** — manage the actual premium trade with your own
premium risk rule (the `premium_sl_pct_suggestion`, default 35%, is only a
starting suggestion, not a rule guarantee). Check liquidity, spread, expiry
and IV before buying any premium.

## Risk basics (educational, not advice)

- Fixed small % of capital risked per trade; preset max trades/day and a
  daily stop — scalping losses compound fast with overtrading.
- Avoid illiquid strikes, very wide spreads, and expiry-day lottery behaviour.
- Paper-trade the exact combo you shortlist for at least a few weeks and log
  premium entry/exit; spot backtest alone is not sufficient.

## File map

| File | Purpose |
|---|---|
| `main.py` | CLI runner: live Fyers scan, outputs |
| `auth.py` | Fyers login flow → saves daily access token |
| `stream.py` | Real-time Data Socket run (ticks → candles → signals) |
| `live_feed.py` | Fyers websocket wrapper + tick→1m candle aggregator |
| `orders.py` | Real-order executor with hard safety gates + order log |
| `config.yaml` | Instruments, timeframes, strategy parameters |
| `strategy.py` | SMA+ICT scoring engine, signal generation |
| `indicators.py` | SMA/EMA/VWAP/RSI/ATR |
| `ict.py` | Swings, FVGs, kill-zones, bias timeframe helpers |
| `demo_data.py` | Synthetic candles for the internal self-test only (`debug_check.py`) |
| `fyers_client.py` | Fyers API v3 candles + option chain (env token) |
| `backtest.py` | Spot-proxy trade evaluation + summary metrics |
| `dashboard.py` | Plotly charts + scanner dashboard HTML |

## Troubleshooting

- **No signals:** check kill-zone time, threshold (try 65), and that the
  combo has ≥60 candles (15m over few days is small).
- **`pip.exe blocked`:** use `python -m pip install ...`.
- **Live empty/error:** token expired (daily), wrong symbol format, or plan
  history limits. Re-generate token and verify the symbol in Fyers.
- **Too many duplicate signals:** run one entry timeframe per instrument.

## v3 additions — 3D UI, AI levels, ML scalper

**3D Next-Gen UI (`outputs/dashboard.html`)**
- Dark Pro glass panels, live IST clock, animated KPI cards, chart first
- Charts draw only the last 600 candles by default (fast, no laggy thousands-bar render)
- **3D Scanner Terrain**: instrument × timeframe × expectancy surface — drag/rotate/zoom/hover
- AI Levels panel + Paper Scalper panel + top-10 scanner/signals panels

**AI-drawn levels (`levels.py`)** — drawn on every chart with labels:
Support/Resistance zones clustered from swing reactions, Equal Highs/Lows (liquidity),
Previous Day High/Low, Day Open, ORB high/low (first 15 min), VWAP ±1SD bands,
dealing-range Equilibrium, nearby strike lines. Nearest Support/Resistance shown in the AI panel.

**ML brain (`ai_model.py`)** — upgraded per `RESEARCH.md` (meta-labeling design)
- LightGBM (fallback HistGradientBoosting) per instrument×timeframe on features
  available at candle close (SMA/VWAP distances, RSI, ATR, BOS/sweep flags + bars-since,
  ICT scores, swing distances, day-range position, streak, realized vol, time…)
- Triple-barrier target: score-implied direction hits Target before SL (timeouts excluded)
- **Expanding walk-forward folds with purged training** + isotonic calibration inside
  each fold — AI probability is attached **only to out-of-fold test signals**
- Paper scalper trades only if calibrated `P ≥ ai_prob_threshold` (config, default 0.55)
  **and** expected value after assumed costs (`cost_atr_fraction`) is positive
- Outputs: `ai_target_prob` in `signals.csv`, metrics in `ai_metrics.csv`, models in `outputs/models/`
- Skip ML with `--no-ai`. Train only on real candles with enough history (30+ days).

**Fully Scalper AI — paper mode (`scalper.py`)**
- One position at a time per combo: signal → paper entry at spot → exit on
  SL / Target / trailing (arms next bar) / time horizon → logged in `paper_trades.csv`
- Summary per combo: `paper_summary_by_combo.csv`
- Live polling loop (needs Fyers token, **paper only, no real orders**):
  ```powershell
  python main.py --scalper-live --instruments NIFTY --timeframes 5 --iterations 0 --poll-seconds 60
  ```
  (`--iterations 1` = one poll; `0` = run forever, Ctrl+C stops)

**Support/Resistance + Institutional (`levels.py`, `institutional.py`)**
- Clean chart shows only the **nearest Support and Resistance lines** (R/S labels) — the full level list is in the AI Levels panel
- Candles are standard filled green/red (TradingView colours)
- Live mode also fetches the Fyers option chain (10 strikes/side) → `outputs/institutional.csv`:
  PCR (OI & volume), Max Pain, India VIX, highest CE-OI strike (OI resistance), highest PE-OI strike (OI support), ATM IVs
- FII/DII daily flows are fetched from NSE in live mode (Fyers does not provide them);
  fallback: place `data/fii_dii.csv` (see `data/fii_dii.csv.example`)
- PCR/Max Pain/VIX load from the live option chain; if the call fails the panel shows a hint instead

## SMC A-to-Z playlist logic implemented (Lectures 1–11)

Source: Guardeer "SMC A to Z" playlist (11 lectures). Implemented causally
(no look-ahead) as scoring context + ML features — per `RESEARCH.md`, ICT
concepts are used as features/filters, not standalone rules:

| Lecture | Logic | Where |
|---|---|---|
| 1–2 Fractal/MTF | HTF bias gates LTF entries; nested-TF structure | `bias_lean` gate + bias features |
| 3 BOS/CHoCH/IDM | Body-close BOS/CHoCH only (wick invalid); IDM = first left swing before confirmed HH/LL; IDM sweep flags | `strategy.py` IDM tracking, `sweep_idm_*`, `dist_idm_*_atr` |
| 4 OB/FVG/Order Flow | FVG valid only in BOS/trend context; OB valid only with FVG beyond it; inside-bar OB expands to mother candle; order-flow pullbacks | FVG context filter, OB FVG check, tap scoring |
| 5 Liquidity | PDH/PDL external liquidity, trend-aligned targets, grab+close bias | causal PDH/PDL features, nearest R/S lines |
| 6 POI hierarchy | IDM sweep → first OB → extreme/last OB; HTF POI refined on LTF | IDM/OB features, bias-TF alignment |
| 7 Block types | Breaker blocks (failed OB flips direction), reclaim taps, rejection via wick features | breaker zones in tap scoring |
| 8 ITH/ITL/STH/STL | Intermediate-term swings (5-bar pivots) vs short-term swings | `ith`/`itl` columns + distance features |
| 9 Bias | Time&Price (prev-day direction), Daily Bias (prev-day grab+close), Dealing Range premium/discount | `prev_day_dir_atr`, `day_range_pos`, PD scoring |
| 10 Killzone/OTE/CBDR/Narrative | Killzone time windows (India-mapped); OTE 62–79% retracement of BOS leg; CBDR window (2–8pm NY) falls outside Indian hours, so PDH/PDL/Day-Open ranges are used instead; narrative = bias+liquidity path | `in_killzone`, `ote_bull/bear`, `ote_retrace_pos` |
| 11 Fractal+Bias+Structure+Liquidity | Top-down: HTF bias → mid-TF pullback POI → LTF last POI entry; displacement+MSS validation | bias gate + BOS/OB/FVG scoring architecture |

Verification: `python debug_check.py` (16 checks incl. no-lookahead prefix,
kill-zone/cooldown, walk-forward AI, scalper integrity, chart contents).

## Roadmap (after paper testing)

- True option-premium backtest per strike/expiry (currently spot points proxy)
- Walk-forward ML retraining per combo
- Telegram/desktop alerts on new signals
- Auto-order — deliberately disabled; only with explicit safety gates
  (capital cap, kill-switch, order confirmation logs) after paper results.
