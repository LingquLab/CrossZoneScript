#!/usr/bin/env python3
"""Read-only check of jobstart_hccl.json super_pod grouping and /mnt/sfsturbo/tilexr/workspaces/d00943142."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REMOTE_PY = r"""
import json, os, subprocess

out = {}
try:
    rt = json.load(open("/user/config/jobstart_hccl.json"))
    out["rt_keys"] = sorted(rt.keys())
    sp_list = rt.get("super_pod_list") or []
    out["super_pod_count"] = len(sp_list)
    out["super_pods"] = []
    for sp in sp_list:
        srvs = [s.get("server_id") for s in (sp.get("server_list") or [])]
        out["super_pods"].append({"super_pod_id": sp.get("super_pod_id"), "servers": srvs})
    srv_list = rt.get("server_list") or []
    out["server_count"] = len(srv_list)
    out["servers_sample"] = [
        {"server_id": s.get("server_id"), "container_ip": s.get("container_ip"),
         "dev_cnt": len(s.get("device") or []),
         "dev0_ip": (s.get("device") or [{}])[0].get("device_ip"),
         "dev0_sp": (s.get("device") or [{}])[0].get("super_device_id")}
        for s in srv_list
    ]
except Exception as e:
    out["rt_err"] = str(e)

for label, path in [
    ("ws_d", "/mnt/sfsturbo/tilexr/workspaces/d00943142"),
    ("ws_d_repos", "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos"),
    ("ws_shared", "/mnt/sfsturbo/tilexr/shared"),
]:
    if os.path.isdir(path):
        out[label] = sorted(os.listdir(path))[:30]
    else:
        out[label] = None

# Check if any TileXR dir exists anywhere under /mnt/sfsturbo/tilexr/workspaces/d00943142
p = subprocess.run("find /mnt/sfsturbo/tilexr/workspaces/d00943142 -maxdepth 3 2>/dev/null | head -n 40",
                   shell=True, capture_output=True, text=True)
out["ws_tree"] = p.stdout.strip().splitlines()

# Check train.py CLI usage (just count args and check if it's standalone loop, no code dump)
tp = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
out["train_dir_files"] = sorted(os.listdir(tp)) if os.path.isdir(tp) else []
print("__HCCL_JSON__" + json.dumps(out, ensure_ascii=False))
"""

def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(REMOTE_PY.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=31000,
        exec_cmd=cmd,
        selected_workers=["worker-0"],
        timeout=60,
    )
    for w in res.get("workers", []):
        for line in (w.get("stdout") or "").splitlines():
            if "__HCCL_JSON__" in line:
                print(line.split("__HCCL_JSON__", 1)[1])
                return
    raise SystemExit("no output: " + json.dumps(res)[:500])

if __name__ == "__main__":
    main()
