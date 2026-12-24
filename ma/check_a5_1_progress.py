#!/usr/bin/env python3
"""Read-only inspection of rank0.log and hccl_rootinfo.json on 08e534e0."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY = """
import glob, json, os
run = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261224_213148_a5_1_stagger_l1"
out = {}
for tag in ("p2p_same", "p2p_cross", "m64_fullmesh"):
    for r in ("rank0.log", "rank8.log"):
        p = f"{run}/nodes/worker-0/results/{tag}/batches/qp16_8/{r}"
        if os.path.isfile(p):
            out[f"{tag}/{r}"] = " | ".join(open(p, errors="replace").read().splitlines()[-12:])[-450:]
ri = json.load(open("/etc/hccl_rootinfo.json"))
lvs = (ri.get("rank_list") or [{}])[0].get("level_list") or []
out["lvs"] = [{"nl": l.get("net_layer"), "id": str(l.get("net_instance_id"))[:12], "type": l.get("net_type"), "addrs": [a.get("addr_type") for a in (l.get("rank_addr_list") or [])]} for l in lvs]
print("__DIAG__" + json.dumps(out, ensure_ascii=False))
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
        selected_workers=["worker-0"], timeout=45,
    )
    out = (res.get("workers") or [{}])[0].get("stdout") or ""
    for ln in out.splitlines():
        if "__DIAG__" in ln:
            print(ln.split("__DIAG__", 1)[1])


if __name__ == "__main__":
    main()
