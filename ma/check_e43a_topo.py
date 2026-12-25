#!/usr/bin/env python3
"""Read-only inspection of exact super_pod_id / L0 / L1 / physical host mapping for all 16 workers of e43a18c5."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY = """
import json, os, subprocess
out = {}
if os.path.isfile("/user/config/jobstart_hccl.json"):
    d = json.load(open("/user/config/jobstart_hccl.json"))
    rl = d.get("rank_list") or []
    seen = {}
    for item in rl:
        key = item.get("server_id") or item.get("host_ip") or item.get("container_ip") or str(item.get("rank_id"))
        if key not in seen:
            seen[key] = {k: item.get(k) for k in sorted(item.keys()) if k not in ("device_id", "device_ip", "rank_id", "super_device_id")}
    out["hccl_rank_keys"] = sorted(rl[0].keys()) if rl else []
    out["hccl_servers_cnt"] = len(seen)
    out["hccl_servers"] = list(seen.values())[:16]
for p in ("/etc/hccl_rootinfo.json",):
    ri = json.load(open(p))
    out["ri_keys"] = sorted(ri.keys())
    out["ri_r0_keys"] = sorted((ri.get("rank_list") or [{}])[0].keys())
env_sub = {k: v for k, v in sorted(os.environ.items()) if any(t in k.upper() for t in ("POD", "NODE", "SUPER", "TOPO", "HOST", "RANK", "MA_"))}
out["env"] = env_sub
print("__TOPO__" + json.dumps(out, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(PY.encode()).decode("ascii")
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'",
        selected_workers=["worker-0", "worker-4", "worker-8", "worker-12"], timeout=45,
    )
    for w in (res.get("workers") or []):
        for ln in (w.get("stdout") or "").splitlines():
            if "__TOPO__" in ln:
                print(f"=== {w['name']} ===")
                print(ln.split("__TOPO__", 1)[1])


if __name__ == "__main__":
    main()
