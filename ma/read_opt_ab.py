#!/usr/bin/env python3
"""Read-only parser for /mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261223_171338_opt_ab_bs1024 rank0.log."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PARSE_PY = """
import glob, json, os, statistics
RUN = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261223_171338_opt_ab_bs1024"
rows = []
errs = {}
for topo in ("single_pod", "dual_pod"):
    p = f"{RUN}/nodes/worker-0/results/{topo}/batches/qp24_8/rank0.log"
    if not os.path.isfile(p):
        continue
    cur_key = None
    cur_rb = 0
    samples = []
    profs = []
    six_b = two_b = mesh_b = 0
    passed = None
    for line in open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line.startswith("URMA_CASE_BEGIN "):
            if cur_key and samples:
                slowest = [max(s) for s in samples]
                p50 = sorted(slowest)[len(slowest)//2]
                tot_bw = (six_b + two_b + mesh_b) / (1000.0 * p50 * 64.0)
                clos_bw = (six_b + two_b) / (1000.0 * p50 * 64.0)
                pb = [sorted([r[i] for r in profs])[len(profs)//2] for i in range(8)] if profs else [0]*8
                rows.append(f"{topo},{cur_key},{cur_rb},{p50:.2f},{tot_bw:.3f},{clos_bw:.3f},{pb[1]:.2f},{pb[2]:.2f},{pb[3]:.2f},{pb[5]:.2f},{pb[7]:.2f},{passed}")
            cur_key = line.split(" ", 1)[1]
            cur_rb = 0
            samples, profs = [], []
            six_b = two_b = mesh_b = 0
            passed = None
        elif line.startswith("URMA_TRAFFIC "):
            cur_rb = json.loads(line.split(" ", 1)[1]).get("row_bytes", 0)
        elif line.startswith("URMA_LEDGER "):
            recs = json.loads(line.split(" ", 1)[1])
            six_b = sum(r[0] for r in recs)
            two_b = sum(r[1] for r in recs)
            mesh_b = sum(r[2] for r in recs)
        elif line.startswith("URMA_SAMPLE "):
            samples.append(json.loads(line.split(" ", 1)[1]))
        elif line.startswith("URMA_PROFILE_BREAKDOWN "):
            profs.append(json.loads(line.split(" ", 1)[1]))
        elif line.startswith("URMA_CASE_PASS ") or line.startswith("URMA_CASE_FAIL "):
            passed = line.startswith("URMA_CASE_PASS ")
        elif "ERROR" in line or "FAIL" in line:
            errs.setdefault(topo, []).append(line[:120])
    if cur_key and samples:
        slowest = [max(s) for s in samples]
        p50 = sorted(slowest)[len(slowest)//2]
        tot_bw = (six_b + two_b + mesh_b) / (1000.0 * p50 * 64.0)
        clos_bw = (six_b + two_b) / (1000.0 * p50 * 64.0)
        pb = [sorted([r[i] for r in profs])[len(profs)//2] for i in range(8)] if profs else [0]*8
        rows.append(f"{topo},{cur_key},{cur_rb},{p50:.2f},{tot_bw:.3f},{clos_bw:.3f},{pb[1]:.2f},{pb[2]:.2f},{pb[3]:.2f},{pb[5]:.2f},{pb[7]:.2f},{passed}")
print("__MA_JSON__" + json.dumps({"rows": rows, "errs": errs}, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    report = mw.run_entry_python(parsed["entry"], key_file, PARSE_PY, timeout=60, ssh_bin=ssh_bin)
    print("HEADER=topo,key,rb,p50_us,tot_bw,clos_bw,six_us,two_us,mesh_us,p0_drn,p1_drn,passed")
    for r in report.get("rows", []):
        print(r)
    if report.get("errs"):
        print("ERRS=" + json.dumps(report["errs"], ensure_ascii=False))


if __name__ == "__main__":
    main()
