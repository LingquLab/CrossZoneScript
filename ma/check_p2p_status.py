#!/usr/bin/env python3
"""Read-only status check for ma-p2p-clos-bw on worker-0."""
import base64, glob, json, sys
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
res_cnt = len(glob.glob(f"{latest}/nodes/worker-0/results/*/*/result.json")) if latest else 0
tags = sorted(os.listdir(f"{latest}/nodes/worker-0/results")) if latest and os.path.isdir(f"{latest}/nodes/worker-0/results") else []
p = subprocess.run("ps -ef | grep -E 'urma_bench|run_dispatch|remote_p2p|cmake' | grep -v grep | head -n 20", shell=True, capture_output=True, text=True)
procs = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
blog = f"/tmp/tilexr/{USER}/{JOB}/build-6ccea233/build.log"
btail = open(blog, errors="replace").read()[-400:] if os.path.isfile(blog) else ""
rlogs = sorted(glob.glob(f"/tmp/tilexr/{USER}/{JOB}/*/runner.log"), key=os.path.getmtime)
ltail = ""
lname = ""
if rlogs:
    lname = rlogs[-1]
    ltail = open(lname, errors="replace").read()[-500:]
rank_logs = sorted(glob.glob(f"{latest}/nodes/worker-0/results/*/*/batches/*/rank0.log"), key=os.path.getmtime) if latest else []
r0tail = ""
if rank_logs:
    r0tail = rank_logs[-1] + " :: " + open(rank_logs[-1], errors="replace").read()[-500:]
print("__RESULT__" + json.dumps({
    "latest": latest, "res_cnt": res_cnt, "tags": tags,
    "procs_cnt": len(procs), "procs_sample": procs[:6],
    "lname": lname, "ltail": ltail, "r0tail": r0tail, "btail": btail
}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    print(f"LATEST={rep.get('latest')} RES_CNT={rep.get('res_cnt')} TAGS={rep.get('tags')} PROCS={rep.get('procs_cnt')}")
    if rep.get("procs_sample"):
        print("PROCS_SAMPLE=" + " | ".join(rep["procs_sample"])[:500])
    if rep.get("lname"):
        print("LNAME=" + str(rep.get("lname")))
        print("LTAIL=" + str(rep.get("ltail")).replace("\n", " | "))
    if rep.get("r0tail"):
        print("R0TAIL=" + str(rep.get("r0tail")).replace("\n", " | "))
    if rep.get("btail") and not rep.get("tags"):
        print("BTAIL=" + str(rep.get("btail")).replace("\n", " | "))


if __name__ == "__main__":
    main()
