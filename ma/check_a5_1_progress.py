#!/usr/bin/env python3
"""Read-only status check of ma-a5-1-stagger progress on 08e534e0."""
import base64, glob, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

PY = """
import glob, json, os, subprocess
runs = sorted(glob.glob("/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/*_a5_1_stagger_l1"))
latest = runs[-1] if runs else None
cnts = {}
if latest:
    for d in sorted(glob.glob(f"{latest}/nodes/*/results/*")):
        parts = d.split("/")
        key = parts[-3] + "/" + parts[-1]
        cnts[key] = len(glob.glob(f"{d}/*/result.json"))
p = subprocess.run("ps -ef | grep -E 'urma_bench|run_dispatch|remote_a5_1' | grep -v grep | head -n 10", shell=True, capture_output=True, text=True)
rlog = ""
for lf in sorted(glob.glob("/tmp/tilexr/d00943142/ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c/*/runner.log")):
    rlog += f"[{os.path.basename(os.path.dirname(lf))}] " + " | ".join(open(lf, errors="replace").read().splitlines()[-3:]) + " || "
print("__ST__" + json.dumps({"latest": latest, "cnts": cnts, "active": len([x for x in p.stdout.splitlines() if x.strip()]), "rlog": rlog[-500:]}, ensure_ascii=False))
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
        if "__ST__" in ln:
            print(ln.split("__ST__", 1)[1])


if __name__ == "__main__":
    main()
