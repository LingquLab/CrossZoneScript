#!/usr/bin/env python3
"""Read-only diagnostic for 16_8_dual_ramp failure on new job 5acee339."""
import glob, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

DIAG_PY = """
import glob, json, os
USER = "d00943142"
JOB = "ma-job-5acee339-e84d-4c74-a5dc-baad80abed7e"
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/*_16_8_dual_ramp"))
latest = runs[-1] if runs else None
out = {"latest": latest, "l1_w0": "", "cnts": {}, "r0_tail": "", "runner_tail": "", "w8_r32_tail": ""}
try:
    ri = json.load(open("/etc/hccl_rootinfo.json"))
    l1s = sorted(set(lv.get("net_instance_id", "") for item in ri.get("rank_list", []) for lv in item.get("level_list", []) if lv.get("net_layer") == 1))
    out["l1_w0"] = l1s
except Exception as e:
    out["l1_w0"] = str(e)
if latest:
    for tag in ("sharetp0", "sharetp1"):
        out["cnts"][tag] = len(glob.glob(f"{latest}/nodes/worker-0/results/{tag}/*/result.json"))
    r0 = f"{latest}/nodes/worker-0/results/sharetp0/batches/qp16_8/rank0.log"
    if os.path.isfile(r0):
        out["r0_tail"] = open(r0, encoding="utf-8", errors="replace").read()[-900:]
    r32 = f"{latest}/nodes/worker-8/results/sharetp0/batches/qp16_8/rank32.log"
    if os.path.isfile(r32):
        out["w8_r32_tail"] = open(r32, encoding="utf-8", errors="replace").read()[-600:]
    rl = f"/tmp/tilexr/{USER}/{JOB}/sharetp0/runner.log"
    if os.path.isfile(rl):
        out["runner_tail"] = open(rl, encoding="utf-8", errors="replace").read()[-600:]
print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    report = mw.run_entry_python(parsed["entry"], key_file, DIAG_PY, timeout=60, ssh_bin=ssh_bin)
    print(f"LATEST={report.get('latest')} CNTS={report.get('cnts')} L1={report.get('l1_w0')}")
    print("RUNNER=" + str(report.get("runner_tail", "")).replace("\n", " | "))
    print("R0=" + str(report.get("r0_tail", "")).replace("\n", " | "))
    print("R32=" + str(report.get("w8_r32_tail", "")).replace("\n", " | "))


if __name__ == "__main__":
    main()
