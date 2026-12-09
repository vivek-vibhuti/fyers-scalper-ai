# Research Report — Finest Algo for Fyers Option-Buying Scalping

_Date: 2026-12-07 · Scope: research only, no code changed in this step._
_Context: Fyers (India), option-buying scalping, candle data (Standard plan),$
SMA + ICT factors, support/resistance and institutional (PCR/VIX/OI) features._

## Executive verdict

**The finest practical algo for your constraints is NOT a pure deep-learning
model and NOT pure ICT rules. It is a López-de-Prado-style meta-labeling system:**

1. A simple, explainable **base signal** (SMA/VWAP trend + structure) generates candidates.
2. ICT / S-R / institutional variables enter only as **features**, never as hardcoded rules.
3. A **gradient-boosting meta-model** (LightGBM/XGBoost) estimates
   `P(target hits before stop)` with triple-barrier labels.
4. Validation is **walk-forward with purged splits**; trading requires positive
   expected value **after premium costs, spread, slippage and theta buffer**.
5. Entry timeframe focus **5m signals with 15–30 min horizon** (1m only as trigger),
   because costs dominate at 1–3 min horizons.

Deep sequence models (ModernTCN/PatchTST) are the best *forecasters* in benchmarks
but directional accuracy ≈ coin-flip (50.08% mean) — RMSE skill ≠ tradable profit.
DeepLOB (tick order-book) and DeepScalper (deep RL) are research-frontier designs
that need tick/LOB data and compute a retail Fyers-candle setup does not have.

---

## 1. What the papers actually found

### 1.1 Intraday ML under transaction costs — Gaona et al., Frontiers in Applied Mathematics and Statistics (2026)
- Decision Tree / Random Forest / XGBoost, 40 assets (equities, FX, crypto),
  1-minute data, horizons 1/3/5/10/15/30 min, walk-forward + Bayesian tuning,
  costs built into labels *and* P&L.
- **30-min horizon was best for most assets within the tested set** (caveat: it is
  the upper boundary, so read as “longer is better”, not “30 is optimal”).
- **After costs, only 5 of 40 assets had positive average return/trade**
  (6 positive cumulative). The winning model/horizon/direction varied by asset —
  there is no universal best model.
- Lesson for us: accuracy ≠ profit. Most published “accurate” intraday models die on costs.

  https://doi.org/10.3389/fams.2026.1888767

### 1.2 Deep-learning architecture benchmark — Saidd (2026), arXiv:2603.16886
- 918 runs, 9 architectures, 12 assets, hourly OHLCV, 4h & 24h horizons,
  equal-budget tuning, chronological splits.
- **ModernTCN ranked #1** (mean rank 1.33, lowest RMSE in 18/24 points),
  **PatchTST #2**. Differences are statistically significant.
- **But mean directional accuracy = 50.08%.** Best price-level forecasting still
  did not produce directional edge in this benchmark.
- Lesson: use sequence models only as a *challenger* against gradient boosting,
  judged on after-cost trading P&L, never on RMSE. (Single-author arXiv paper — treat as suggestive.)

  https://arxiv.org/abs/2603.16886 · PatchTST: https://arxiv.org/abs/2211.14730 (ICLR 2023)

### 1.3 DeepLOB — Zhang, Zohren & Roberts, IEEE Trans. Signal Processing (2019)
- CNN (spatial LOB structure) + LSTM (temporal) predicts mid-price movement from
  **tick limit-order-book data**; stable out-of-sample accuracy on 1 year of LSE
  quotes and transfers across instruments.
- Lesson: the strongest scalping signal in the literature is order-book imbalance —
  but it needs tick LOB data. Fyers Standard candles cannot feed DeepLOB.
  Revisit only with Prime tick/Trade-by-Tick data.

  https://arxiv.org/abs/1808.03668

### 1.4 DeepScalper — Sun et al. (2022), arXiv:2201.09058
- Risk-aware deep RL for intraday futures: dueling Q-network with action branching,
  hindsight-bonus reward, encoder–decoder macro/micro market embedding,
  risk auxiliary task. Beats baselines on 3 years / 6 futures by their metrics.
- Lesson: impressive research design, but RL needs a faithful simulator (latency,
  fees, slippage, partial fills). Sim-to-live gap is the known failure mode.
  Not deployable responsibly from retail candle data today.

  https://arxiv.org/abs/2201.09058

### 1.5 The validation/labeling framework — López de Prado (AFML, 2018); Bailey & López de Prado (2014/2016)
- **Triple-barrier labels** (take-profit / stop-loss / time exit) instead of
  “up/down next bar” — matches how trades actually exit.
- **Meta-labeling:** a simple base rule decides direction; the ML model only
  decides *whether to take the trade* (probability), which improves precision.
- **Purged/embargoed CV + CPCV, Deflated Sharpe Ratio, Probability of Backtest
  Overfitting** — the correct antidotes to overlapping labels and strategy-selection bias.
- Lesson: this framework is the finest *practical* contribution. Our current
  single 70/30 RandomForest split should be upgraded to walk-forward purged CV.

  AFML (2018), Wiley · Deflated Sharpe Ratio, J. Portfolio Management 40(5), SSRN 2460551 ·
  Probability of Backtest Overfitting, J. Computational Finance (2016)

### 1.6 Momentum / moving averages — Moskowitz, Ooi & Pedersen (2012); Brock et al. (1992) and successors
- Time-series momentum (past 1–12 month returns predict next month) across
  58 liquid futures/indices — the strongest academic support for trend/SMA regimes.
- Moving-average rules showed historical predictive power, but later work
  (White reality check; Harvey–Liu–Zhu requiring t > 3 after mining) warns that
  most simple crossover “edges” are data-snooped.
- Lesson: keep SMA/VWAP as a **regime/bias feature**, not a standalone trigger.

  J. Financial Economics 104 (2012), doi:10.1016/j.jfineco.2011.11.003

### 1.7 ICT / Smart Money Concepts — two large mechanical tests (2026)
- **StatOasis (648 backtests, daily SPY/QQQ/DIA/IWM):** order blocks, FVGs,
  liquidity sweeps and OTE codified mechanically. None showed a significant
  forward-return edge (only 1 of 32 t-stats ≥ 2); **0 of 648 beat buy-and-hold
  on net profit**. Order blocks were the only family whose variants beat a
  frequency-matched coin flip on a majority of variants in all four markets.
  https://statoasis.com/overfit/research/ict-backtest-what-survives
- **Krueger Algorithms (3,308 rules, 5m/15m, 10 markets, 2015–2022 + holdout):**
  OB/FVG hit a 1R target 48–52% of resolved trades (chance = 50%) and 2R 27–33%
  (chance = 33%); median net per trade negative after spread+slippage;
  retest entries no better than immediate entries; the best sweep candidate
  failed on holdout (t = 0.34). A G10-FX preprint (Mahadzva 2026) similarly found
  sweeps predict **continuation**, not the taught reversal.
  https://kruegeralgorithms.com/en/research/smart-money-concepts-tested
- Lesson: ICT has **no demonstrated standalone edge** in mechanical tests.
  Keep BOS/FVG/OB/sweep only as ML features and let Indian walk-forward data
  decide if they add anything. (Both studies note limits: mechanical definitions,
  daily/CFD data, discretionary intraday craft is untested.)

### 1.8 Support/resistance levels — Osler (2000, 2003)
- Published FX S/R levels bounced 60.8% vs 56.2% for arbitrary levels in the same
  data (+4.6 pp) — a real but modest effect; stops cluster just beyond round numbers.
- Lesson: S/R zones are legitimate *context features* (distance to level,
  bounce/acceptance), with small expected effect size.

### 1.9 India VIX / PCR (institutional positioning)
- NSE/Indian studies: Nifty returns are negatively related to India VIX changes,
  and VIX significantly predicts subsequent Nifty realized volatility (GARCH-X).
- PCR evidence is mixed and horizon-dependent; treat PCR/OI walls/Max Pain as
  **regime features validated walk-forward**, not standalone buy/sell rules.
- Lesson: include VIX level/change, PCR-OI, PCR-Vol, distance to max-pain and to
  the highest-OI CE/PE strikes as features — exactly the institutional panel we built.

---

## 2. Model ranking for YOUR constraints (Fyers candles, option buying)

| Rank | Approach | Why |
|---|---|---|
| 1 | **LightGBM/XGBoost meta-labeler on triple-barrier labels** | Best fit for tabular OHLCV+option features; fast, calibratable, explainable (SHAP); walk-forward proven in 2026 intraday study |
| 2 | RandomForest (current) | Robust baseline; keep as sanity benchmark |
| 3 | ModernTCN / PatchTST sequence model | Best forecasters in 918-run benchmark, but directional accuracy ≈50% — challenger only, judged on after-cost P&L |
| 4 | DeepLOB (CNN+LSTM on order book) | Strongest scalping literature, but needs tick LOB data (Prime TBT) — not Standard candles |
| 5 | DeepScalper-style deep RL | Research frontier; needs simulator + tick data; sim-to-live gap risk |
| 6 | Pure ICT rules / pure SMA crossover | Weakest evidence as standalone systems (see §1.6–1.7) |

## 3. The finest algo blueprint (recommended upgrade)

1. **Data:** longest Fyers 1m history per instrument + futures continuous series
   for volume; save an option-chain snapshot every live poll (PCR, VIX, OI walls,
   Max Pain distance, ATM IV/skew, approximate delta).
2. **Candidates (base alpha):** trend regime prints a candidate only when
   SMA50/VWAP/BOS align — direction from the rule, confidence from the ML.
3. **Features:** multi-horizon vol-normalized returns, distances to SMA/VWAP/
   S-R/FVG/OB (in ATR units), RSI/MACD/Bollinger-z, body/wick shape, volume ratio,
   time-of-day, VIX level+change, PCRs, distance to Max Pain & OI walls.
4. **Labels:** triple barrier in **premium space** once ATM premium history is
   collected (stop/target/time); until then spot triple-barrier + cost buffer.
5. **Model:** LightGBM meta-classifier, isotonic/Platt calibration,
   threshold chosen by walk-forward **expected value after costs**, not accuracy.
6. **Validation:** expanding walk-forward, purged+embargoed folds, locked final
   holdout, Deflated-Sharpe-style reporting per instrument×timeframe×regime;
   costs stressed at 1.5× (brokerage+STT/exchange/GST/stamp+spread+slippage).
7. **Decision:** trade only if `P(meta) ≥ threshold` **and**
   `EV = P·TP − (1−P)·SL − costs > buffer`; position risk fixed-fractional
   (paper: 0.25–0.5% capital/trade), regime off-switch on VIX spikes.
8. **Options overlay:** require expected spot move > `(round-trip costs + theta) / delta`;
   prefer ATM/high-delta liquid strikes; avoid late-day theta crush entries.

## 4. What changes vs. the current build (next step, on your approval)

- Replace single-split RandomForest with walk-forward LightGBM meta-model + calibration
- Triple-barrier labels (spot proxy now, premium space after snapshot collection)
- Full cost model in backtest & paper scalper (charges + spread stress test)
- Focus candidates on 5m entries / 15–30 min horizon (Frontiers 2026 finding)
- Locked-holdout + deflated-Sharpe style metrics in the scanner matrix
- Keep the clean chart (candles + prediction + nearest S/R) — research does not
  need more lines on the chart; the model consumes the features silently

## 5. Caveats

- Several 2026 sources are preprints/blogs, not peer-reviewed; weight given accordingly.
- No published study validates a complete *retail Fyers option-buying scalping*
  system — the blueprint above is the evidence-based assembly of the strongest parts.
- Every edge must be re-proven on **your** Indian data, walk-forward, after costs.
  Research tells us where to look; only locked-out-of-sample results earn real capital.

## Key sources
- Gaona et al. (2026), Frontiers AMS — https://doi.org/10.3389/fams.2026.1888767
- Saidd (2026), arXiv:2603.16886 (918-experiment benchmark) · Nie et al. (2023), arXiv:2211.14730 (PatchTST)
- Zhang et al. (2019), arXiv:1808.03668 (DeepLOB) · Sun et al. (2022), arXiv:2201.09058 (DeepScalper)
- López de Prado (2018), Advances in Financial ML · Bailey et al., Deflated Sharpe / PBO (SSRN 2460551)
- Moskowitz, Ooi & Pedersen (2012), JFE — https://doi.org/10.1016/j.jfineco.2011.11.003
- StatOasis ICT study (648 tests) · Krueger Algorithms SMC study (3,308 rules)
- Osler (2000) FRBNY S/R study · Osler (2003) J. Finance stop-loss clustering
- NSE working papers on India VIX & Nifty realized volatility
