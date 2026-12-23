#!/usr/bin/env python3
"""Read-only inspect of per-rank URMA_SAMPLE and URMA_PROFILE_BREAKDOWN from 20261223_150929_tilexr_prof_bs1024."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REMOTE_PY = r"""
import glob, json, statistics

run_root = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261223_150929_tilexr_prof_bs1024/nodes/worker-0/results"
out = []
for topo in ("single_pod", "dual_pod"):
    for p in sorted(glob.glob(f"{run_root}/{topo}/*qp24_8*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        if c["row_bytes"] != 10240:
            continue
        # Last round rank_us (64 ranks)
        r_us = d["rounds"][2]["rank_us"]
        podA = r_us[:32]
        podB = r_us[32:]
        pb = d.get("profile_breakdown_us") or {}
        out.append({
            "topo": topo, "mode": c["group_mode"],
            "podA_min_med_max": [round(min(podA),2), round(statistics.median(podA),2), round(max(podA),2)],
            "podB_min_med_max": [round(min(podB),2), round(statistics.median(podB),2), round(max(podB),2)],
            "kernel_p50": round(d["slowest_rank_us"]["p50"], 2),
            "p0_sub": round(pb["p0_submit_us"]["p50"], 2),
            "p0_drn": round(pb["p0_drain_us"]["p50"], 2),
            "p1_sub": round(pb["p1_submit_us"]["p50"], 2),
            "p1_drn": round(pb["p1_drain_us"]["p50"], 2),
            "six_us": round(pb["six_us"]["p50"], 2),
            "two_us": round(pb["two_us"]["p50"], 2),
        })
print("__INSP__" + json.dumps(out, ensure_ascii=False))
"""

def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(REMOTE_PY.encode()).decode("ascii")
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'",
        selected_workers=["worker-0"], timeout=60,
    )
    for ln in (res["workers"][0].get("stdout") or "").splitlines():
        if "__INSP__" in ln:
            print(ln.split("__INSP__", 1)[1])
            return
    raise SystemExit("no output")

if __name__ == "__main__":
    main()
