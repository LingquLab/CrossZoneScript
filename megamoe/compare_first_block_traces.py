#!/usr/bin/env python3
"""Read-only comparison of Dispatch startup & first-block arrival timings across
the 3 saved trace runs in green Windows Downloads (no SSH, no NPU touch)."""

import json
from pathlib import Path

RUNS = [
    ("c8db154_host_layout", "20261224_151824_dc32_fused_64p_rebased_c8db154"),
    ("7e80032_faststart", "20261224_154439_dc32_fused_64p_faststart_7e80032"),
    ("5b4c4a4_b5poll64", "20261224_160642_dc32_fused_64p_b5poll_5b4c4a4"),
]


def analyze_chrome_trace(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    evs = data.get("traceEvents", [])
    d_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 0]
    g_evs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 2]

    def first_ts(lst, name):
        m = [e["ts"] for e in lst if e.get("name") == name]
        return round(min(m), 2) if m else None

    def first_end(lst, name):
        m = [e["ts"] + e["dur"] for e in lst if e.get("name") == name]
        return round(min(m), 2) if m else None

    def range_ts_end(lst, name):
        m = [e for e in lst if e.get("name") == name]
        if not m:
            return None
        return [round(min(e["ts"] for e in m), 2), round(max(e["ts"] + e["dur"] for e in m), 2), len(m)]

    # First 6 routed blocks: RecvPlanEmit & RecvXReadyPub (by block id a0)
    plan_by_b = {}
    for e in d_evs:
        if e.get("name") == "RecvPlanEmit":
            b = e.get("args", {}).get("a0", -1)
            plan_by_b[b] = (round(e["ts"], 2), round(e["ts"] + e["dur"], 2))
    xr_by_b = {}
    for e in d_evs:
        if e.get("name") == "RecvXReadyPub":
            b = e.get("args", {}).get("a0", -1)
            xr_by_b[b] = round(e["ts"], 2)
    hc_by_b = {}
    for e in d_evs:
        if e.get("name") == "RecvHelpCopy":
            b = e.get("args", {}).get("a0", -1)
            hc_by_b.setdefault(b, []).append((round(e["ts"], 2), round(e["ts"] + e["dur"], 2), round(e["dur"], 2)))

    first_blocks = []
    for b in sorted(xr_by_b.keys())[:6]:
        p = plan_by_b.get(b)
        hcs = hc_by_b.get(b, [])
        hc_min_ts = min(x[0] for x in hcs) if hcs else None
        hc_max_end = max(x[1] for x in hcs) if hcs else None
        hc_max_dur = max(x[2] for x in hcs) if hcs else None
        first_blocks.append({
            "b": b,
            "plan": list(p) if p else None,
            "xready": xr_by_b[b],
            "hc_cnt": len(hcs),
            "hc_start": hc_min_ts,
            "hc_end": hc_max_end,
            "hc_max_dur": hc_max_dur,
            "plan_to_xr": round(xr_by_b[b] - p[1], 2) if p else None,
        })

    # First SendDoorbell (db0)
    dbs = sorted([e for e in d_evs if e.get("name") == "SendDoorbell"], key=lambda x: x["ts"])
    db0_range = [round(dbs[0]["ts"], 2), round(dbs[0]["ts"] + dbs[0]["dur"], 2)] if dbs else None

    # First FusedRouteMetaCount (TX scan start)
    tx_scans = [e for e in d_evs if e.get("name") == "FusedRouteMetaCount"]
    tx_scan_start = [round(min(e["ts"] for e in tx_scans), 2), round(max(e["ts"] for e in tx_scans), 2)] if tx_scans else None
    tx_scan_end = [round(min(e["ts"] + e["dur"] for e in tx_scans), 2), round(max(e["ts"] + e["dur"] for e in tx_scans), 2)] if tx_scans else None

    # D pool_envelope start
    d_env = [e for e in d_evs if e.get("name") == "pool_envelope"]
    d_env_start = [round(min(e["ts"] for e in d_env), 2), round(max(e["ts"] for e in d_env), 2)] if d_env else None

    # First routed GMM1 tile (check G events)
    g_routed = [e for e in g_evs if "GMM1" in str(e.get("name", "")) and "Sh" not in str(e.get("name", ""))]
    first_g_routed = round(min(e["ts"] for e in g_routed), 2) if g_routed else None

    return {
        "file": path.name,
        "d_env_start": d_env_start,
        "tx_scan_start": tx_scan_start,
        "tx_scan_end": tx_scan_end,
        "route_rdy_end": first_end(d_evs, "RouteReadyPublish"),
        "db0": db0_range,
        "first_plan_ts": first_ts(d_evs, "RecvPlanEmit"),
        "first_xready_ts": first_ts(d_evs, "RecvXReadyPub"),
        "first_g_routed_ts": first_g_routed,
        "d_end_ts": first_end(d_evs, "DEndPublish"),
        "first_6_blocks": first_blocks,
    }


def main():
    dl = Path.home() / "Downloads"
    out = {}
    for label, dirname in RUNS:
        d = dl / dirname
        if not d.exists():
            out[label] = {"missing": str(d)}
            continue
        res = {}
        for f in sorted(d.glob("chrome_trace_*.json")):
            key = "rank0" if "rank0_rank0" in f.name else "slowest"
            res[key] = analyze_chrome_trace(f)
        out[label] = res
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
