#!/usr/bin/env python3
"""Clean up only our own e3629554 stray bench procs and inspect worker-0 IPv4 + jobstart_hccl.json on 08e534e0."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY_CLEAN = """
import os, signal
killed = 0
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        cmd = " ".join(a.decode("utf-8", "replace") for a in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\\x00") if a)
        if "TileXR-dispatch-e3629554" in cmd:
            os.kill(pid, signal.SIGKILL)
            killed += 1
    except Exception:
        pass
print(f"__KILLED__={killed}")
"""

PY_NET = """
import json, os, socket, subprocess
ip4 = subprocess.run("ip -4 -o addr show", shell=True, capture_output=True, text=True).stdout.splitlines()
ri = json.load(open("/etc/hccl_rootinfo.json"))
l3 = [l for l in ((ri.get("rank_list") or [{}])[0].get("level_list") or []) if l.get("net_layer") == 3]
hccl = {}
if os.path.isfile("/user/config/jobstart_hccl.json"):
    d = json.load(open("/user/config/jobstart_hccl.json"))
    hccl["keys"] = sorted(d.keys())
    hccl["sp_cnt"] = len(d.get("super_pod_list") or [])
    hccl["srv_cnt"] = len(d.get("server_list") or [])
    if d.get("super_pod_list"):
        hccl["sp_sample"] = d["super_pod_list"][:2]
    elif d.get("server_list"):
        hccl["srv_sample"] = [{"id": s.get("server_id"), "sp": s.get("super_pod_id")} for s in d["server_list"][:4]]
s_test = {}
for ip in ["12.16.21.20", "0.0.0.0"]:
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sk.bind((ip, 29501))
        sk.close()
        s_test[ip] = "OK"
    except Exception as e:
        s_test[ip] = str(e)
print("__NET__" + json.dumps({"ip4": ip4, "l3": l3, "bind": s_test, "hccl": hccl}, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")

    b64c = base64.b64encode(PY_CLEAN.encode()).decode("ascii")
    rc = mw.run_remote(parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
                       exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64c}\").decode())'",
                       selected_workers=None, timeout=45)
    killed_tot = sum(int(ln.split("__KILLED__=")[1]) for w in (rc.get("workers") or []) for ln in (w.get("stdout") or "").splitlines() if "__KILLED__=" in ln)
    print(f"KILLED_STRAY_E3629554={killed_tot}")

    b64n = base64.b64encode(PY_NET.encode()).decode("ascii")
    rn = mw.run_remote(parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
                       exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64n}\").decode())'",
                       selected_workers=["worker-0"], timeout=30)
    for ln in ((rn.get("workers") or [{}])[0].get("stdout") or "").splitlines():
        if "__NET__" in ln:
            print(ln.split("__NET__", 1)[1])


if __name__ == "__main__":
    main()
