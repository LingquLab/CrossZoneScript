#!/usr/bin/env python3
"""Read-only inspection of /etc/hccl_rootinfo.json on worker-0 and worker-8."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REMOTE_PY = r"""
import json, os, socket

def walk(obj, key, out):
    if isinstance(obj, dict):
        if key in obj:
            out.append(obj)
        for v in obj.values():
            walk(v, key, out)
    elif isinstance(obj, list):
        for v in obj:
            walk(v, key, out)

ri = json.load(open("/etc/hccl_rootinfo.json"))
topos = []
walk(ri, "topo_file_path", topos)
devs = []
walk(ri, "device_id", devs)
sample_addrs = []
if devs:
    addrs = []
    walk(devs[0], "addr", addrs)
    for a in addrs:
        sample_addrs.append({
            "addr_type": a.get("addr_type"),
            "addr_len": len(str(a.get("addr", ""))),
            "addr_prefix": str(a.get("addr", ""))[:12],
            "ports": a.get("ports"),
            "plane_id": a.get("plane_id"),
        })
# Check superpod / layer info in /etc/hccl_rootinfo.json
layers = []
if devs:
    for lv in (devs[0].get("level_list") or []):
        layers.append({
            "net_layer": lv.get("net_layer"),
            "net_instance_id": lv.get("net_instance_id"),
            "net_type": lv.get("net_type"),
            "addr_cnt": len(lv.get("rank_addr_list") or []),
            "addr_types": [x.get("addr_type") for x in (lv.get("rank_addr_list") or [])],
        })
out = {
    "host": socket.gethostname(),
    "top_keys": sorted(ri.keys()),
    "topo_file_path": [t.get("topo_file_path") for t in topos],
    "device_cnt": len(devs),
    "device_ids": [d.get("device_id") for d in devs],
    "local_ids": [d.get("local_id") for d in devs],
    "dev0_layers": layers,
    "dev0_addrs": sample_addrs,
}
print("__RI__" + json.dumps(out, ensure_ascii=False))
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
        selected_workers=["worker-0", "worker-8"], timeout=60,
    )
    out = {}
    for w in res.get("workers", []):
        for ln in (w.get("stdout") or "").splitlines():
            if "__RI__" in ln:
                out[w["name"]] = json.loads(ln.split("__RI__", 1)[1])
    print(json.dumps(out, ensure_ascii=False))

if __name__ == "__main__":
    main()
