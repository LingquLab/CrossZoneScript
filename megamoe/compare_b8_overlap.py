#!/usr/bin/env python3
"""Compare Pool W / Pool G / Pool D b=8 helper copy timelines at t=0..75us across all 3 saved traces."""

import json
from pathlib import Path

RUNS = [
    ("450e6e8", "20261224_141315_dc32_fused_64p_clean"),
    ("c8db154", "20261224_151824_dc32_fused_64p_rebased_c8db154"),
    ("7e80032", "20261224_154439_dc32_fused_64p_faststart_7e80032"),
]


def inspect(path: Path) -> dict:
    evs = json.loads(path.read_text(encoding="utf-8")).get("traceEvents", [])
    w_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 1 and e.get("tid") == 0 and e.get("name") in ("W1_Expand", "W2_Expand")]
    w_evs.sort(key=lambda e: e["ts"])
    w_first4 = [[e["name"], e.get("args", {}).get("a0"), round(e["ts"], 2), round(e["ts"] + e["dur"], 2), round(e["dur"], 2)] for e in w_evs[:4]]

    d_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 0]
    b8_hc = sorted([
        [e["tid"], round(e["ts"], 2), round(e["ts"] + e["dur"], 2), round(e["dur"], 2)]
        for e in d_evs if e.get("name") == "RecvHelpCopy" and e.get("args", {}).get("a0") == 8
    ], key=lambda x: x[1])
    b8_plan = [
        [e["tid"], round(e["ts"], 2), round(e["ts"] + e["dur"], 2)]
        for e in d_evs if e.get("name") == "RecvPlanEmit" and e.get("args", {}).get("a0") == 8
    ]
    b9_hc = sorted([
        [e["tid"], round(e["ts"], 2), round(e["ts"] + e["dur"], 2), round(e["dur"], 2)]
        for e in d_evs if e.get("name") == "RecvHelpCopy" and e.get("args", {}).get("a0") == 9
    ], key=lambda x: x[1])

    # Count how many Pool G tiles are active during b8_hc window
    g_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 2 and e.get("name") != "pool_envelope"]
    g_active_at_40 = sum(1 for e in g_evs if e["ts"] <= 42.0 <= e["ts"] + e["dur"])
    g_active_at_48 = sum(1 for e in g_evs if e["ts"] <= 48.0 <= e["ts"] + e["dur"])

    # Count Pool D TX SendDoorbell active during b8_hc window
    if b8_hc:
        t0, t1 = b8_hc[0][1], max(x[2] for x in b8_hc)
        tx_db_overlap = sum(1 for e in d_evs if e.get("name") == "SendDoorbell" and e["ts"] < t1 and e["ts"] + e["dur"] > t0)
        s_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 3 and e.get("name") != "pool_envelope"]
        s_overlap = sum(1 for e in s_evs if e["ts"] < t1 and e["ts"] + e["dur"] > t0)
    else:
        tx_db_overlap = 0
        s_overlap = 0

    return {
        "w_first4": w_first4,
        "b8_plan": b8_plan,
        "b8_hc": b8_hc,
        "b9_hc": b9_hc,
        "g_at_42_48": [g_active_at_40, g_active_at_48],
        "tx_db_overlap_b8": tx_db_overlap,
        "s_overlap_b8": s_overlap,
    }


def main():
    dl = Path.home() / "Downloads"
    out = {}
    for label, dirname in RUNS:
        d = dl / dirname
        res = {}
        for f in sorted(d.glob("chrome_trace_*.json")):
            key = "rank0" if "rank0_rank0" in f.name else "slowest"
            res[key] = inspect(f)
        out[label] = res
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
