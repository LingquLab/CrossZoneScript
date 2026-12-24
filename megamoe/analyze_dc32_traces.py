#!/usr/bin/env python3
"""Read-only analysis of the already-downloaded 64P trace & cluster summary JSONs
in C:\\Users\\z00813871\\Downloads\\20261224_135908_dc32_fused_64p.
"""

import json
from pathlib import Path

BASE = Path.home() / "Downloads" / "20261224_135908_dc32_fused_64p"


def main():
    summary = json.loads((BASE / "profile_cluster_summary.json").read_text(encoding="utf-8"))
    ranks = summary["ranks"]

    # Sort by total_wall_us to see fastest (late starter?) vs slowest
    by_wall = sorted(ranks, key=lambda x: x["total_wall_us"])
    compact = [
        [
            r["rank"],
            round(r["total_wall_us"], 1),
            round(r["acl_event_us"], 1),
            round(r["d_end_us"], 1),
            round(r["g_end_us"], 1),
            round(r["c_first_send_us"], 1),
            round(r["c_notify_done_us"], 1),
            round(r["c_first_reduce_us"], 1),
            round(r["gap_c_net_wait_us"], 1),
        ]
        for r in by_wall
    ]

    def inspect_trace(fn):
        data = json.loads((BASE / fn).read_text(encoding="utf-8"))
        evs = data.get("traceEvents", [])
        d_evs = [
            e for e in evs
            if e.get("ph") == "X" and e.get("pid") == 0 and e.get("name") != "pool_envelope"
        ]
        d_evs.sort(key=lambda e: e["ts"] + e["dur"])
        # Find big time gaps in Dispatch events
        late_d = [
            {
                "name": e["name"],
                "tid": e["tid"],
                "ts": round(e["ts"], 1),
                "end": round(e["ts"] + e["dur"], 1),
                "dur": round(e["dur"], 1),
                "a0": e.get("args", {}).get("a0"),
                "a1": e.get("args", {}).get("a1"),
            }
            for e in d_evs[-25:]
        ]
        # Also check Pool D envelopes for workers 0..31
        d_env = sorted(
            [
                {"tid": e["tid"], "ts": round(e["ts"], 1), "end": round(e["ts"] + e["dur"], 1)}
                for e in evs
                if e.get("ph") == "X" and e.get("pid") == 0 and e.get("name") == "pool_envelope"
            ],
            key=lambda x: x["tid"],
        )
        # Check Pool C events
        c_evs = sorted(
            [
                {"name": e["name"], "tid": e["tid"], "ts": round(e["ts"], 1), "end": round(e["ts"] + e["dur"], 1)}
                for e in evs
                if e.get("ph") == "X" and e.get("pid") == 4
            ],
            key=lambda x: (x["name"], x["ts"]),
        )
        return {
            "d_env_min_max": {
                "tx0_15_end": [min(x["end"] for x in d_env if x["tid"] < 16), max(x["end"] for x in d_env if x["tid"] < 16)],
                "rx16_31_end": [min(x["end"] for x in d_env if x["tid"] >= 16), max(x["end"] for x in d_env if x["tid"] >= 16)],
            },
            "late_d_last25": late_d,
            "c_send_range": [
                min((x["ts"] for x in c_evs if x["name"] == "C_SendData"), default=0),
                max((x["end"] for x in c_evs if x["name"] == "C_SendData"), default=0),
            ],
            "c_notify_range": [
                min((x["ts"] for x in c_evs if x["name"] == "C_NotifyReady"), default=0),
                max((x["end"] for x in c_evs if x["name"] == "C_NotifyReady"), default=0),
            ],
            "c_reduce_range": [
                min((x["ts"] for x in c_evs if x["name"] == "C_Reduce"), default=0),
                max((x["end"] for x in c_evs if x["name"] == "C_Reduce"), default=0),
            ],
        }

    out = {
        "cols": ["rank", "wall", "acl", "d_end", "g_end", "c_fsend", "c_notify", "c_fred", "c_net_wait"],
        "fastest_12": compact[:12],
        "slowest_12": compact[-12:],
        "trace_r0": inspect_trace("chrome_trace_rank0_rank0.json"),
        "trace_r62": inspect_trace("chrome_trace_slowest_rank62.json"),
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
