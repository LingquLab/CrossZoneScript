#!/usr/bin/env python3
"""Compact (<2KB) read-only inspection of superpod/L0/L1 topology for all 16 workers of e43a18c5."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY = """
import json, os
d = json.load(open("/user/config/jobstart_hccl.json"))
rl = d.get("rank_list") or []
print("HCCL_KEYS=" + json.dumps(sorted(rl[0].keys()) if rl else []))
seen = []
got = set()
for item in rl:
    k = item.get("server_id") or item.get("host_ip") or item.get("container_ip")
    if k in got:
        continue
    got.add(k)
    row = {f: item.get(f) for f in ("server_id", "host_ip", "container_ip", "super_pod_id", "pod_id", "chassis_id", "rack_id", "node_name", "host_name") if f in item}
    lvs = {}
    for lv in (item.get("level_list") or []):
        lvs[str(lv.get("net_layer"))] = str(lv.get("net_instance_id", ""))[:12]
    row["lvs"] = lvs
    seen.append(row)
for i, r in enumerate(seen):
    print(f"S{i}=" + json.dumps(r, ensure_ascii=False))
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
        selected_workers=["worker-0"], timeout=30,
    )
    out = (res.get("workers") or [{}])[0].get("stdout") or ""
    for ln in out.splitlines():
        if ln.startswith("HCCL_KEYS=") or ln.startswith("S"):
            print(ln)


if __name__ == "__main__":
    main()
