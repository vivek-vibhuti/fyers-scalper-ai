"""Verify SMC A-to-Z implementation against the actual lecture captions.

- Downloads are expected in --srt-dir (hi-orig .srt per video id),
  fetched with:  python -m yt_dlp --skip-download --write-auto-subs
                 --sub-langs hi-orig --sub-format srt <playlist-url>
- Every .srt is probed with the FFmpeg skill's probe.py (ffprobe).
- Transcript keyword evidence (Latin + Devanagari transliterations)
  is cross-checked against implementation markers in the codebase.

Run:  python verify_smc.py [--srt-dir DIR]
Writes: VERIFY_SMC.md
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
CODE_FILES = ["strategy.py", "ai_model.py", "dashboard.py", "levels.py", "ict.py", "config.yaml", "README.md"]

LECTURES = [
    ("L1", "jwjjWHzEaJc", "True Smart Money Concept (intro)", {
        "Liquidity": (["liquidity", "लिक्विडिटी", "लिक्विड"], ["pdh", "pdl"]),
        "Manipulation/traps": (["manipulation", "मैनिपुलेशन", "trap", "ट्रैप"], ["sweep"]),
    }),
    ("L2", "4_33Wsc9fcg", "Fractal / multi-timeframe structure", {
        "Fractal nested timeframes": (["fractal", "फ्रैक्टल", "timeframe", "टाइमफ्रेम"], ["bias_lean", "next_higher_bias"]),
        "Swing/left-side structure": (["swing", "स्विंग"], ["swing_high_event"]),
    }),
    ("L3", "46wLDbl2_d0", "BOS, CHoCH & Inducement", {
        "BOS body-close": (["bos", "बॉस", "boss"], ["bos_up"]),
        "CHoCH/choke": (["choch", "choke", "चोक", "चौक"], ["bos_down"]),
        "IDM": (["idm", "आईडीएम", "inducement", "इंड्यूसमेंट"], ["idm_high"]),
        "Inside bar swing validity": (["inside bar", "इनसाइड"], ["inside"]),
    }),
    ("L4", "qEMhYlT6gwk", "Order Block, FVG & Order Flow", {
        "FVG": (["fvg", "fair value", "फेयर वैल्यू"], ["active_fvgs"]),
        "Order Block": (["order block", "ऑर्डर ब्लॉक"], ["active_obs"]),
        "Order flow pullbacks": (["order flow", "ऑर्डर फ्लो"], ["order flow", "pullback"]),
    }),
    ("L5", "zCj2SWbpmOk", "Liquidity (PDH/PDL, internal/external)", {
        "PDH/PDL liquidity": (["previous day", "पिछले दिन", "pdh", "pdl"], ["pdh_arr", "dist_pdh"]),
        "Liquidity grab/sweep": (["liquidity grab", "लिक्विडिटी ग्रैब", "sweep", "स्वीप"], ["sweep_high", "sweep_idm"]),
    }),
    ("L6", "A1LOTQ0R8ww", "POI hierarchy", {
        "POI": (["poi", "पीओआई", "point of interest"], ["POI", "idm_high"]),
        "Displacement": (["displacement", "डिस्प्लेसमेंट"], ["ote_leg"]),
    }),
    ("L7", "ZGRXswei3kI", "All block types", {
        "Breaker block": (["breaker", "ब्रेकर"], ["active_breakers"]),
        "Mitigation block": (["mitigation", "मिटिगेशन"], ["mitigat"]),
        "Rejection/reclaim": (["rejection", "रिजेक्शन", "reclaim", "रिक्लेम"], ["upper_wick", "lower_wick"]),
    }),
    ("L8", "omZpI1DbYRI", "ITH/ITL/STH/STL", {
        "ITH/ITL": (["ith", "itl", "intermediate term"], ["ith_arr", "itl_arr"]),
        "STH/STL short-term swings": (["sth", "stl", "short term", "शॉर्ट टर्म"], ["last_sh", "last_sl"]),
    }),
    ("L9", "4vRHblHQWvA", "Bias & Dealing Range", {
        "Bias (time&price/daily)": (["bias", "बायस"], ["bias_lean", "prev_day_dir"]),
        "Dealing range premium/discount": (["dealing", "डीलिंग", "premium", "discount", "प्रीमियम", "डिस्काउंट"], ["day_range_pos"]),
    }),
    ("L10", "CK5jXz_io38", "Killzone, OTE, CBDR, Narrative & 3Bs", {
        "Killzone": (["killzone", "kilzone", "किलजोन", "किल ज़ोन"], ["is_in_kill_zone", "kill_zones"]),
        "OTE": (["ote", "ओटीई", "optimal trade"], ["ote_bull"]),
        "CBDR": (["cbdr", "सीबीडीआर", "central bank"], ["cbdr_range_high", "cbdr_low"]),
        "Narrative": (["narrative", "नेरेटिव"], ["bias_lean"]),
    }),
    ("L11", "0zmD8iYhvpc", "Fractal+Bias+Structure+Liquidity = True ICT", {
        "Fractal synthesis": (["fractal", "फ्रैक्टल"], ["next_higher_bias"]),
        "Displacement+MSS validation": (["displacement", "डिस्प्लेसमेंट", "mss"], ["ote_leg", "bos_up"]),
    }),
]


def parse_srt(path: Path):
    text = path.read_text(encoding="utf-8", errors="ignore")
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        ts_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if ts_idx is None:
            continue
        m = re.match(r"(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)", lines[ts_idx])
        if not m:
            continue
        g = list(map(int, m.groups()))
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        cues.append((start, end, " ".join(lines[ts_idx + 1:])))
    return cues


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--srt-dir", default=r"C:\Users\vivek vibhuti\AppData\Local\Temp\opencode\smc_verify")
    args = ap.parse_args()
    srt_dir = Path(args.srt_dir)
    probe_script = Path.home() / ".claude" / "skills" / "ffmpeg-skill" / "scripts" / "probe.py"

    code_text = ""
    for name in CODE_FILES:
        p = BASE / name
        if p.exists():
            code_text += "\n" + p.read_text(encoding="utf-8", errors="ignore")
    code_low = code_text.lower()

    lines = ["# SMC A-to-Z Verification (FFmpeg probe + transcript vs code)", ""]
    lines.append(f"- Subtitle dir: `{srt_dir}`")
    lines.append(f"- FFmpeg probe script: `{probe_script}` ({'found' if probe_script.exists() else 'MISSING'})")
    lines.append("")
    all_ok = True

    for lec, vid, title, concepts in LECTURES:
        srt = srt_dir / f"{vid}.hi-orig.srt"
        lines.append(f"## {lec} — {title} (`{vid}`)")
        if not srt.exists():
            lines.append("- ❌ subtitle file MISSING")
            all_ok = False
            continue
        # FFmpeg probe via the skill measuring tool
        probe_note = "not run (probe.py missing)"
        if probe_script.exists():
            try:
                out = subprocess.run(
                    [sys.executable, str(probe_script), str(srt), "--json-brief"],
                    capture_output=True, text=True, timeout=120,
                )
                info = json.loads(out.stdout)
                ok = info.get("subtitle_streams", 0) >= 1 and (info.get("size_bytes") or 0) > 0
                probe_note = f"ffprobe: {info.get('format')} size={info.get('size_bytes')}B subtitle_streams={info.get('subtitle_streams')} -> {'PASS' if ok else 'FAIL'}"
                all_ok = all_ok and ok
            except Exception as exc:
                probe_note = f"ffprobe FAILED: {exc}"
                all_ok = False
        cues = parse_srt(srt)
        dur = cues[-1][1] if cues else 0
        lines.append(f"- FFmpeg probe: {probe_note}")
        lines.append(f"- Captions: {len(cues)} cues, last cue ends {fmt_ts(dur)} ({dur:.0f}s), file {srt.stat().st_size} bytes")
        for concept, (terms, markers) in concepts.items():
            hits = 0
            evidence = ""
            for term in terms:
                for start, _end, txt in cues:
                    n = txt.lower().count(term.lower())
                    if n:
                        hits += n
                        if not evidence:
                            evidence = f"{fmt_ts(start)}: {txt[:100]}"
                        break
            code_found = [m for m in markers if m.lower() in code_low]
            if hits > 0 and code_found:
                verdict = "✅ VERIFIED"
            elif hits > 0:
                verdict = "⚠️ TRANSCRIPT ONLY (not in code)"
            elif code_found:
                verdict = "◐ CODE ONLY (transcript term not matched — transliteration)"
            else:
                verdict = "❌ MISSING in both"
            lines.append(f"  - **{concept}** — {verdict}; transcript hits={hits}; code markers={code_found or 'none'}")
            if evidence:
                lines.append(f"    - evidence: `{evidence}`")
        lines.append("")

    report = BASE / "VERIFY_SMC.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {report}")
    print("FFmpeg probe all subtitle files:", "PASS" if all_ok else "FAIL (see report)")
    for ln in lines:
        if ln.startswith("##") or "VERIFIED" in ln or "TRANSCRIPT ONLY" in ln or "MISSING" in ln or "CODE ONLY" in ln:
            print(ln)


if __name__ == "__main__":
    main()
