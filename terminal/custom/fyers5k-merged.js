// Fyers 5k Scalp Assistant (merged) — port of the Pine v3 algo logic.
// User votes (6): TEMA9, EMA5/20, BB100 basis, MACD(12,26,9), StochRSI(8,8,3,3), VWAP.
// Algo score (0..100): SMA 9/21/50 stack + ICT structure (BOS/CHoCH/sweep/FVG) + RSI zone.
// Signal: majority of 6 votes + algo >= 60 + kill-zone (IST 9:15-11:30, 13:30-15:00).
// Markers: CE (below bar) / PE (above bar) on rising edge. No look-ahead: pivots
// only count swingLen bars after they form.
export default {
  name: "Fyers 5k Scalp (merged)",
  overlay: true,
  inputs: [
    { key: "majorityNeed", label: "Majority needed (of 6)", type: "int", default: 4, min: 1, max: 6 },
    { key: "swingLen", label: "ICT Swing Length", type: "int", default: 5, min: 1 },
    { key: "killZone", label: "Kill-Zones (IST)", type: "select", options: ["On", "Off"], default: "On" },
  ],
  outputs: [
    { key: "tema", label: "TEMA 9", kind: "line", color: "#ab47bc", lineWidth: 2 },
    { key: "ema5", label: "EMA 5", kind: "line", color: "#26a69a", lineWidth: 2 },
    { key: "ema20", label: "EMA 20", kind: "line", color: "#ef5350", lineWidth: 2 },
    { key: "bbBasis", label: "BB Basis 100", kind: "line", color: "#787b86", lineWidth: 1 },
    { key: "bbUpper", label: "BB Upper", kind: "line", color: "#b71c1c", lineWidth: 1 },
    { key: "bbLower", label: "BB Lower", kind: "line", color: "#00695c", lineWidth: 1 },
    { key: "vwap", label: "VWAP (IST session)", kind: "line", color: "#ffffff", lineWidth: 1 },
    { key: "sma50", label: "SMA 50 (algo)", kind: "line", color: "#90a4ae", lineWidth: 1 },
  ],
  calc(bars, p, ta) {
    const n = bars.length;
    const close = ta.source(bars, "close");
    const high = ta.source(bars, "high");
    const low = ta.source(bars, "low");
    const vol = ta.source(bars, "volume");

    const tema = ta.tema(close, 9);
    const ema5 = ta.ema(close, 5);
    const ema20 = ta.ema(close, 20);
    const sma9 = ta.sma(close, 9);
    const sma21 = ta.sma(close, 21);
    const sma50 = ta.sma(close, 50);
    const bbBasis = ta.sma(close, 100);
    const sd = ta.stdev(close, 100);
    const bbUpper = bbBasis.map((b, i) => b + 2.5 * sd[i]);
    const bbLower = bbBasis.map((b, i) => b - 2.5 * sd[i]);
    const rsi = ta.rsi(close, 14);
    const macdObj = ta.macd(close, 12, 26, 9);

    // StochRSI(8,8,3,3)
    const rsi8 = ta.rsi(close, 8);
    const stochRaw = new Array(n).fill(NaN);
    for (let i = 7; i < n; i++) {
      let lo = Infinity, hi = -Infinity;
      for (let j = i - 7; j <= i; j++) { lo = Math.min(lo, rsi8[j]); hi = Math.max(hi, rsi8[j]); }
      stochRaw[i] = hi > lo ? ((rsi8[i] - lo) / (hi - lo)) * 100 : 50;
    }
    const stochK = ta.sma(stochRaw, 3);
    const stochD = ta.sma(stochK, 3);

    // Session VWAP (IST day, cumulative typical price * volume)
    const vwap = new Array(n).fill(NaN);
    {
      let curDay = null, pv = 0, vv = 0;
      for (let i = 0; i < n; i++) {
        const day = Math.floor((bars[i].time + 19800) / 86400);
        if (day !== curDay) { curDay = day; pv = 0; vv = 0; }
        const tp = (high[i] + low[i] + close[i]) / 3;
        const v = Number.isFinite(vol[i]) ? vol[i] : 0;
        pv += tp * v; vv += v;
        vwap[i] = vv > 0 ? pv / vv : tp;
      }
    }

    const swingLen = Math.max(1, p.swingLen | 0);
    const markers = [];
    let swingH = NaN, swingL = NaN, structTrend = 0;
    let prevCe = false, prevPe = false;

    for (let i = 0; i < n; i++) {
      const prevSwingH = swingH, prevSwingL = swingL;
      // Confirm pivot at i-swingLen (no look-ahead: only now is it known)
      const cIdx = i - swingLen;
      if (cIdx >= swingLen) {
        let isHigh = true, isLow = true;
        for (let j = cIdx - swingLen; j <= cIdx + swingLen; j++) {
          if (high[j] > high[cIdx]) isHigh = false;
          if (low[j] < low[cIdx]) isLow = false;
        }
        if (isHigh) swingH = high[cIdx];
        if (isLow) swingL = low[cIdx];
      }
      const bosUp = Number.isFinite(prevSwingH) && close[i] > prevSwingH && close[i - 1] <= prevSwingH;
      const bosDn = Number.isFinite(prevSwingL) && close[i] < prevSwingL && close[i - 1] >= prevSwingL;
      const chochUp = bosUp && structTrend === -1;
      const chochDn = bosDn && structTrend === 1;
      if (bosUp) structTrend = 1;
      if (bosDn) structTrend = -1;
      const sweepBull = Number.isFinite(prevSwingL) && low[i] < prevSwingL && close[i] > prevSwingL;
      const sweepBear = Number.isFinite(prevSwingH) && high[i] > prevSwingH && close[i] < prevSwingH;
      const bullFVG = i >= 2 && low[i] > high[i - 2];
      const bearFVG = i >= 2 && high[i] < low[i - 2];

      if (i < 100 || !Number.isFinite(stochK[i]) || !Number.isFinite(macdObj.hist[i])) {
        prevCe = false; prevPe = false;
        continue;
      }

      const bullCount =
        (close[i] > tema[i] ? 1 : 0) + (ema5[i] > ema20[i] ? 1 : 0) +
        (close[i] > bbBasis[i] ? 1 : 0) + (macdObj.macd[i] > macdObj.signal[i] ? 1 : 0) +
        (stochK[i] > stochD[i] ? 1 : 0) + (close[i] > vwap[i] ? 1 : 0);
      const bearCount = 6 - bullCount;

      let algoLong = 0;
      if (close[i] > sma50[i]) algoLong += 15;
      if (sma9[i] > sma21[i] && sma21[i] > sma50[i]) algoLong += 20; else if (sma9[i] > sma21[i]) algoLong += 10;
      if (close[i] > vwap[i]) algoLong += 15;
      if (structTrend === 1) algoLong += 15;
      if (rsi[i] >= 50 && rsi[i] <= 70) algoLong += 10; else if (rsi[i] > 40 && rsi[i] < 80) algoLong += 5;
      if (ema5[i] > ema20[i]) algoLong += 10;
      if (macdObj.hist[i] > 0) algoLong += 10;
      if (bullFVG || sweepBull || bosUp || chochUp) algoLong += 5;

      let algoShort = 0;
      if (close[i] < sma50[i]) algoShort += 15;
      if (sma9[i] < sma21[i] && sma21[i] < sma50[i]) algoShort += 20; else if (sma9[i] < sma21[i]) algoShort += 10;
      if (close[i] < vwap[i]) algoShort += 15;
      if (structTrend === -1) algoShort += 15;
      if (rsi[i] <= 50 && rsi[i] >= 30) algoShort += 10; else if (rsi[i] < 60 && rsi[i] > 20) algoShort += 5;
      if (ema5[i] < ema20[i]) algoShort += 10;
      if (macdObj.hist[i] < 0) algoShort += 10;
      if (bearFVG || sweepBear || bosDn || chochDn) algoShort += 5;

      const mins = Math.floor(((bars[i].time + 19800) % 86400) / 60);
      const inKill = (mins >= 555 && mins <= 690) || (mins >= 810 && mins <= 900);
      const killOK = p.killZone !== "Off" ? inKill : true;

      const ceReady = bullCount >= p.majorityNeed && algoLong >= 60 && killOK && rsi[i] < 75;
      const peReady = bearCount >= p.majorityNeed && algoShort >= 60 && killOK && rsi[i] > 25;

      if (ceReady && !prevCe) {
        markers.push({ time: bars[i].time, position: "belowBar", shape: "arrowUp", color: "#26a69a", text: "CE" });
      }
      if (peReady && !prevPe) {
        markers.push({ time: bars[i].time, position: "aboveBar", shape: "arrowDown", color: "#f23645", text: "PE" });
      }
      prevCe = ceReady; prevPe = peReady;
    }

    return { tema, ema5, ema20, bbBasis, bbUpper, bbLower, vwap, sma50, markers };
  },
};
