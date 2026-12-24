#!/usr/bin/env python3
"""Read-only collector for completed ma-p2p-clos-bw results on SFS Turbo."""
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
import glob, json, os, subprocess
USER = "d00943142"
JOB = "ma-job-b9db057a-c06e-4853-860e-08173a9db68c"
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/*_p2p_clos_bw"))
latest = runs[-1] if runs else None
rows = []
fails = []
tags = []
if latest and os.path.isdir(f"{latest}/nodes/worker-0/results"):
    tags = sorted(os.listdir(f"{latest}/nodes/worker-0/results"))
    for tag in tags:
        topo = "dual_pod" if tag.startswith("dp_") else "same_pod"
        st = "st1" if "_st1_" in tag else "st0"
        out_dir = f"{latest}/nodes/worker-0/results/{tag}"
        for p in sorted(glob.glob(f"{out_dir}/*/result.json")):
            d = json.load(open(p))
            c = d.get("case") or {}
            if d.get("passed") is False:
                fails.append({"tag": tag, "name": d.get("name"), "err": d.get("error")})
                continue
            bw = d.get("bandwidth_gb_s_per_rank") or {}
            pb = d.get("profile_breakdown_us") or {}
            kernel_us = (pb.get("kernel_us") or {}).get("p50") or d["slowest_rank_us"]["p50"]
            clos_bw = (bw.get("clos") or {}).get("p50") or 0.0
            six_us = (pb.get("six_us") or {}).get("p50") or 0.0
            two_us = (pb.get("two_us") or {}).get("p50") or 0.0
            six_b = sum(r.get("clos_six_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, d.get("world", 16))
            two_b = sum(r.get("clos_two_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, d.get("world", 16))
            six_bw = (six_b / (1000.0 * six_us)) if six_us > 0 else 0.0
            two_bw = (two_b / (1000.0 * two_us)) if two_us > 0 else 0.0
            rows.append(
                f"{topo},{st},{c['six']}:{c['two']},{c['bs']},{c['row_bytes']},"
                f"{kernel_us:.2f},{clos_bw:.3f},{six_us:.2f},{six_bw:.3f},{two_us:.2f},{two_bw:.3f}"
            )
p = subprocess.run("ps -ef | grep -E 'urma_bench|run_dispatch' | grep -v grep | wc -l", shell=True, capture_output=True, text=True)
active = int((p.stdout or "0").strip() or 0)
r0fail = ""
if fails and latest:
    for f0 in fails[:2]:
        rlogs = sorted(glob.glob(f"{latest}/nodes/worker-0/results/{f0['tag']}/batches/*/rank0.log"))
        if rlogs:
            r0fail += f0["tag"] + ": " + open(rlogs[-1], errors="replace").read()[-350:] + " || "
print("__MA_JSON__" + json.dumps({
    "latest": latest, "tags": tags, "active": active,
    "cnt": len(rows), "fail_cnt": len(fails), "fails": fails[:5], "r0fail": r0fail, "rows": rows
}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=60, ssh_bin=ssh_bin)
    print(f"LATEST={rep.get('latest')} ACTIVE={rep.get('active')} PASS={rep.get('cnt')} FAIL={rep.get('fail_cnt')} TAGS={rep.get('tags')}")
    if rep.get("fails"):
        print("FAILS=" + json.dumps(rep["fails"], ensure_ascii=False))
    if rep.get("r0fail"):
        print("R0FAIL=" + str(rep["r0fail"]).replace("\n", " | "))
    print("HEADER=topo,st,qps,bs,rb,kernel_us,clos_bw,six_us,six_bw,two_us,two_bw")
    for r in (rep.get("rows") or []):
        print(r)


if __name__ == "__main__":
    main()
