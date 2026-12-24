#!/usr/bin/env python3
"""Read-only probe of the new 16-worker ModelArts job: hostnames, supernodes, NPU processes, and SFS Turbo."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

NODE_PY = """
import json, os, socket, subprocess
host = socket.gethostname()
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
npu_pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
train_cnt = 0
others = []
for pid in npu_pids:
    try:
        cmd = " ".join(a.decode("utf-8", "replace") for a in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\\x00") if a)
    except Exception:
        cmd = "<err>"
    if "train.py" in cmd:
        train_cnt += 1
    else:
        others.append(cmd[:60])
sp_id = ""
try:
    ri = json.load(open("/etc/hccl_rootinfo.json"))
    for lv in (ri.get("rank_list") or [{}])[0].get("level_list", []):
        if lv.get("net_layer") == 0:
            sp_id = str(lv.get("net_instance_id", ""))[:12]
except Exception:
    pass
sfs_ok = os.path.isfile("/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-5c71c0b5/bin/urma_bench")
print("__P__" + json.dumps({"host": host, "npu_cnt": len(npu_pids), "train": train_cnt, "other": len(others), "other_sample": others[:2], "l0": sp_id, "sfs_bin": sfs_ok}, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(NODE_PY.encode()).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=cmd, selected_workers=None, timeout=90,
    )
    print(f"ALL_OK={res.get('all_ok')} CNT={res.get('queried_count')}/{res.get('worker_count')} MA_JOB={res.get('ma_job_name')} NFS={[m.get('mountpoint') for m in (res.get('shared_nfs_mounts') or [])]}")
    for w in res.get("workers", []):
        info = {}
        for ln in (w.get("stdout") or "").splitlines():
            if "__P__" in ln:
                info = json.loads(ln.split("__P__", 1)[1])
        print(f"{w['name']},{w['ip']}:{w.get('ssh_port')},{info.get('host')},l0={info.get('l0')},npu={info.get('npu_cnt')}(train={info.get('train')},oth={info.get('other')}),sfs_bin={info.get('sfs_bin')}")
    if not res.get("all_ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
