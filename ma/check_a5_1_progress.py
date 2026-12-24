#!/usr/bin/env python3
"""Read latest a5_1_stagger_l1 rank0.log directly from SFS Turbo (no MOTD)."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY = """
import glob, json, os
runs = sorted(glob.glob("/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/*_a5_1_stagger_l1"))
latest = runs[-1]
out = {"latest": latest}
for p in sorted(glob.glob(f"{latest}/nodes/*/results/*/batches/qp16_8/rank*.log"))[:6]:
    rel = p.split(latest + "/nodes/", 1)[1]
    out[rel] = " | ".join(open(p, errors="replace").read().splitlines()[-12:])[-450:]
print("__R0__" + json.dumps(out, ensure_ascii=False))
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
    for ln in ((res.get("workers") or [{}])[0].get("stdout") or "").splitlines():
        if "__R0__" in ln:
            print(ln.split("__R0__", 1)[1])


if __name__ == "__main__":
    main()
