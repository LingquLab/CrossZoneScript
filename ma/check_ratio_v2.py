#!/usr/bin/env python3
"""Read-only check of *_clos_ratio_v2 results, logs, and current 8-node NPU idle status."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    remote_py = r"""
import glob, json, os
USER = "d00943142"
JOB = "ma-job-b9db057a-c06e-4853-860e-08173a9db68c"
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/*_clos_ratio_v2"))
latest = runs[-1] if runs else None
rows = []
if latest:
    for p in sorted(glob.glob(f"{latest}/nodes/worker-0/results/*/*/result.json")):
        d = json.load(open(p))
        if d.get("passed") is False:
            continue
        c = d["case"]
        bw = d.get("bandwidth_gb_s_per_rank") or {}
        pb = d.get("profile_breakdown_us") or {}
        kernel_us = (pb.get("kernel_us") or {}).get("p50") or d["slowest_rank_us"]["p50"]
        clos_bw = (bw.get("clos") or {}).get("p50") or 0.0
        six_us = (pb.get("six_us") or {}).get("p50") or 0.0
        two_us = (pb.get("two_us") or {}).get("p50") or 0.0
        div = d.get("bandwidth_divisor") or d.get("world") or 64
        six_b = sum(r.get("clos_six_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, div)
        two_b = sum(r.get("clos_two_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, div)
        six_bw = (six_b / (1000.0 * six_us)) if six_us > 0 else 0.0
        two_bw = (two_b / (1000.0 * two_us)) if two_us > 0 else 0.0
        rows.append(f"{c['six']}:{c['two']},{c['group_mode']},{c['row_bytes']},{kernel_us:.2f},{clos_bw:.3f},{six_bw:.3f},{two_bw:.3f}")
bin_ok = os.access(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/TileXR-dispatch-0f255cb9/bin/urma_bench", os.X_OK)
blog = f"/tmp/tilexr/{USER}/{JOB}/build-0f255cb9/build.log"
btail = open(blog, errors="replace").read()[-300:] if os.path.isfile(blog) else ""
rlog = f"/tmp/tilexr/{USER}/{JOB}/qp16_8/runner.log"
rtail = open(rlog, errors="replace").read()[-400:] if os.path.isfile(rlog) else ""
print("__MA_JSON__" + json.dumps({"latest": latest, "bin_ok": bin_ok, "cnt": len(rows), "rows": rows, "btail": btail, "rtail": rtail}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    print(f"LATEST={rep.get('latest')} BIN_OK={rep.get('bin_ok')} CNT={rep.get('cnt')}")
    if rep.get("btail") and not rep.get("bin_ok"):
        print("BTAIL=" + str(rep["btail"]).replace("\n", " | "))
    if rep.get("rtail") and rep.get("cnt", 0) < 24:
        print("RTAIL=" + str(rep["rtail"]).replace("\n", " | "))
    print("HEADER=qps,mode,rb,kernel_us,clos_bw,six_bw,two_bw")
    for r in (rep.get("rows") or []):
        print(r)


if __name__ == "__main__":
    main()
