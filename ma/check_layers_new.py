#!/usr/bin/env python3
"""Read-only check of net_layer 0/1/2/3 net_instance_ids across all 16 workers of 5acee339."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

NODE_PY = """
import json, socket
host = socket.gethostname()
layers = {}
try:
    ri = json.load(open("/etc/hccl_rootinfo.json"))
    for lv in (ri.get("rank_list") or [{}])[0].get("level_list", []):
        layers[str(lv.get("net_layer"))] = {
            "id": lv.get("net_instance_id", ""),
            "type": lv.get("net_type", ""),
            "addrs": len(lv.get("rank_addr_list") or []),
            "types": sorted(set(a.get("addr_type", "") for a in (lv.get("rank_addr_list") or []))),
        }
except Exception as e:
    layers["err"] = str(e)
print("__L__" + json.dumps({"host": host, "layers": layers}, ensure_ascii=False))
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
        exec_cmd=cmd, selected_workers=None, timeout=60,
    )
    for w in res.get("workers", []):
        info = {}
        for ln in (w.get("stdout") or "").splitlines():
            if "__L__" in ln:
                info = json.loads(ln.split("__L__", 1)[1])
        print(f"{w['name']},{info.get('host')},{json.dumps(info.get('layers'), ensure_ascii=False)}")


if __name__ == "__main__":
    main()
