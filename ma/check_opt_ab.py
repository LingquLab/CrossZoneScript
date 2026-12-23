#!/usr/bin/env python3
"""Read-only status check for opt_ab_bs1024 on worker-0."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PROBE_PY = """
import glob, json, os
USER = "d00943142"
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/*_opt_ab_bs1024"))
latest = runs[-1] if runs else None
out = {"latest": latest, "sp_cnt": 0, "dp_cnt": 0, "active": [], "sp_log": "", "dp_log": "", "r0_tail": ""}
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    try:
        cmd = " ".join(a.decode("utf-8", "replace") for a in open(f"/proc/{s}/cmdline", "rb").read().split(b"\\x00") if a)
        if any(k in cmd for k in ("urma_bench", "run_dispatch.py", "opt_ab")):
            out["active"].append({"pid": int(s), "cmd": cmd[:120]})
    except Exception:
        pass
if latest:
    for k, topo in (("sp_cnt", "single_pod"), ("dp_cnt", "dual_pod")):
        out[k] = len(glob.glob(f"{latest}/nodes/worker-0/results/{topo}/*/result.json"))
    for k, topo in (("sp_log", "single_pod"), ("dp_log", "dual_pod")):
        lp = f"/tmp/tilexr/{USER}/ma-job-4f641ec7-305a-4eee-9f78-2b663351d044/{topo}/runner.log"
        if os.path.isfile(lp):
            out[k] = open(lp, encoding="utf-8", errors="replace").read()[-600:]
    r0s = sorted(glob.glob(f"{latest}/nodes/worker-0/results/*/batches/qp*/rank0.log"), key=os.path.getmtime)
    if r0s:
        out["r0_path"] = r0s[-1]
        out["r0_tail"] = open(r0s[-1], encoding="utf-8", errors="replace").read()[-800:]
print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    report = mw.run_entry_python(parsed["entry"], key_file, PROBE_PY, timeout=60, ssh_bin=ssh_bin)
    print(f"LATEST={report.get('latest')} SP={report.get('sp_cnt')} DP={report.get('dp_cnt')} ACTIVE={len(report.get('active') or [])}")
    if report.get("active"):
        print("ACTIVE=" + json.dumps(report["active"], ensure_ascii=False))
    if report.get("sp_log"):
        print("SP_LOG=" + report["sp_log"].replace("\n", " | "))
    if report.get("dp_log"):
        print("DP_LOG=" + report["dp_log"].replace("\n", " | "))
    if report.get("r0_tail"):
        print("R0_TAIL=" + report["r0_tail"].replace("\n", " | "))


if __name__ == "__main__":
    main()
