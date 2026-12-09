# SMC A-to-Z Verification (FFmpeg probe + transcript vs code)

- Subtitle dir: `C:\Users\vivek vibhuti\AppData\Local\Temp\opencode\smc_verify`
- FFmpeg probe script: `C:\Users\vivek vibhuti\.claude\skills\ffmpeg-skill\scripts\probe.py` (found)

## L1 — True Smart Money Concept (intro) (`jwjjWHzEaJc`)
- FFmpeg probe: ffprobe: srt size=44285B subtitle_streams=1 -> PASS
- Captions: 335 cues, last cue ends 0:14:04 (845s), file 44285 bytes
  - **Liquidity** — ✅ VERIFIED; transcript hits=2; code markers=['pdh', 'pdl']
    - evidence: `0:04:34: मैनिपुलेट करते हैं और वहां पर लिक्विडिटी`
  - **Manipulation/traps** — ✅ VERIFIED; transcript hits=1; code markers=['sweep']
    - evidence: `0:08:56: ट्रैप हो जाते हो जब यह सारी नॉलेज आप`

## L2 — Fractal / multi-timeframe structure (`4_33Wsc9fcg`)
- FFmpeg probe: ffprobe: srt size=57283B subtitle_streams=1 -> PASS
- Captions: 475 cues, last cue ends 0:28:32 (1713s), file 57283 bytes
  - **Fractal nested timeframes** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['bias_lean', 'next_higher_bias']
  - **Swing/left-side structure** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['swing_high_event']

## L3 — BOS, CHoCH & Inducement (`46wLDbl2_d0`)
- FFmpeg probe: ffprobe: srt size=273276B subtitle_streams=1 -> PASS
- Captions: 2063 cues, last cue ends 1:27:04 (5225s), file 273276 bytes
  - **BOS body-close** — ✅ VERIFIED; transcript hits=1; code markers=['bos_up']
    - evidence: `0:00:40: बॉस बोलते हैं दूसरा है चेंज ऑफ करैक्टर`
  - **CHoCH/choke** — ✅ VERIFIED; transcript hits=1; code markers=['bos_down']
    - evidence: `0:00:42: जिसे हम चौक बोलते हैं एंड थर्ड है`
  - **IDM** — ✅ VERIFIED; transcript hits=2; code markers=['idm_high']
    - evidence: `0:00:36: इंड्यूसमेंट जिसे हम आईडीएम भी बोलते हैं`
  - **Inside bar swing validity** — ✅ VERIFIED; transcript hits=1; code markers=['inside']
    - evidence: `1:00:24: साइड में रहती मतलब इनसाइड बार रहता तो ये`

## L4 — Order Block, FVG & Order Flow (`qEMhYlT6gwk`)
- FFmpeg probe: ffprobe: srt size=198263B subtitle_streams=1 -> PASS
- Captions: 1538 cues, last cue ends 1:05:28 (3928s), file 198263 bytes
  - **FVG** — ✅ VERIFIED; transcript hits=1; code markers=['active_fvgs']
    - evidence: `0:03:33: फेयर वैल्यू गैप इंबैलेंस बनता है ठीक है`
  - **Order Block** — ✅ VERIFIED; transcript hits=1; code markers=['active_obs']
    - evidence: `0:00:04: एफपीजी क्या होता है ऑर्डर ब्लॉक क्या`
  - **Order flow pullbacks** — ✅ VERIFIED; transcript hits=1; code markers=['order flow', 'pullback']
    - evidence: `0:00:06: होता है एंड ऑर्डर फ्लो क्या होता है साथ`

## L5 — Liquidity (PDH/PDL, internal/external) (`zCj2SWbpmOk`)
- FFmpeg probe: ffprobe: srt size=283242B subtitle_streams=1 -> PASS
- Captions: 2192 cues, last cue ends 1:31:46 (5507s), file 283242 bytes
  - **PDH/PDL liquidity** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['pdh_arr', 'dist_pdh']
  - **Liquidity grab/sweep** — ✅ VERIFIED; transcript hits=3; code markers=['sweep_high', 'sweep_idm']
    - evidence: `0:06:54: थी देन यहां पर लिक्विडिटी ग्रैब करके आधे`

## L6 — POI hierarchy (`A1LOTQ0R8ww`)
- FFmpeg probe: ffprobe: srt size=255580B subtitle_streams=1 -> PASS
- Captions: 1969 cues, last cue ends 1:25:09 (5109s), file 255580 bytes
  - **POI** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['POI', 'idm_high']
  - **Displacement** — ✅ VERIFIED; transcript hits=1; code markers=['ote_leg']
    - evidence: `0:44:09: दूंगा ठीक है कि डिस्प्लेसमेंट वाली`

## L7 — All block types (`ZGRXswei3kI`)
- FFmpeg probe: ffprobe: srt size=328163B subtitle_streams=1 -> PASS
- Captions: 2516 cues, last cue ends 1:48:36 (6516s), file 328163 bytes
  - **Breaker block** — ✅ VERIFIED; transcript hits=1; code markers=['active_breakers']
    - evidence: `0:02:51: मिटिगेशन ब्लॉक ब्रेकर ब्लॉक रिजेक्शन`
  - **Mitigation block** — ✅ VERIFIED; transcript hits=1; code markers=['mitigat']
    - evidence: `0:02:51: मिटिगेशन ब्लॉक ब्रेकर ब्लॉक रिजेक्शन`
  - **Rejection/reclaim** — ✅ VERIFIED; transcript hits=2; code markers=['upper_wick', 'lower_wick']
    - evidence: `0:02:51: मिटिगेशन ब्लॉक ब्रेकर ब्लॉक रिजेक्शन`

## L8 — ITH/ITL/STH/STL (`omZpI1DbYRI`)
- FFmpeg probe: ffprobe: srt size=298640B subtitle_streams=1 -> PASS
- Captions: 2355 cues, last cue ends 1:50:51 (6652s), file 298640 bytes
  - **ITH/ITL** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['ith_arr', 'itl_arr']
  - **STH/STL short-term swings** — ✅ VERIFIED; transcript hits=1; code markers=['last_sh', 'last_sl']
    - evidence: `0:30:23: है ये जो शॉर्ट टर्म लो है ठीक है`

## L9 — Bias & Dealing Range (`4vRHblHQWvA`)
- FFmpeg probe: ffprobe: srt size=408678B subtitle_streams=1 -> PASS
- Captions: 3166 cues, last cue ends 2:18:54 (8334s), file 408678 bytes
  - **Bias (time&price/daily)** — ✅ VERIFIED; transcript hits=1; code markers=['bias_lean', 'prev_day_dir']
    - evidence: `0:00:17: हम लर्न करने वाले हैं कि बायस क्या होते`
  - **Dealing range premium/discount** — ✅ VERIFIED; transcript hits=3; code markers=['day_range_pos']
    - evidence: `0:02:09: सेकंड है डेली बायस एंड थर्ड जो है डीलिंग`

## L10 — Killzone, OTE, CBDR, Narrative & 3Bs (`CK5jXz_io38`)
- FFmpeg probe: ffprobe: srt size=592847B subtitle_streams=1 -> PASS
- Captions: 4671 cues, last cue ends 3:34:35 (12875s), file 592847 bytes
  - **Killzone** — ✅ VERIFIED; transcript hits=1; code markers=['is_in_kill_zone', 'kill_zones']
    - evidence: `1:25:48: कम हो जाए राइट नाउ जो है हम किलजोन की`
  - **OTE** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['ote_bull']
  - **CBDR** — ⚠️ TRANSCRIPT ONLY (not in code); transcript hits=2; code markers=none
    - evidence: `0:06:38: पॉइंट सीबीडीआर सीबीडीआर को हम डेप्थ में`
  - **Narrative** — ◐ CODE ONLY (transcript term not matched — transliteration); transcript hits=0; code markers=['bias_lean']

## L11 — Fractal+Bias+Structure+Liquidity = True ICT (`0zmD8iYhvpc`)
- FFmpeg probe: ffprobe: srt size=853735B subtitle_streams=1 -> PASS
- Captions: 6778 cues, last cue ends 5:16:38 (18999s), file 853735 bytes
  - **Fractal synthesis** — ✅ VERIFIED; transcript hits=1; code markers=['next_higher_bias']
    - evidence: `0:00:17: हम समझने वाले हैं कि फ्रैक्टल नेचर क्या`
  - **Displacement+MSS validation** — ✅ VERIFIED; transcript hits=1; code markers=['ote_leg', 'bos_up']
    - evidence: `0:06:37: डिस्प्लेसमेंट और यह सारी चीजों के थ्रू`
