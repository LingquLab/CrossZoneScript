#!/usr/bin/env python3
"""Read-only comparison of N1_legacy_isolated (train_iters=30) vs A1_base (train_iters=60) loss/LR."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

REMOTE = r"""import json, re
from pathlib import Path
base = Path(r"BASE_PLACEHOLDER")
def parse(p):
    out = {}
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        mi = re.search(r"iteration\s+(\d+)\s*/\s*(\d+)", ln)
        if not mi: continue
        it = int(mi.group(1))
        ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
        mr = re.search(r"learning rate\s*:\s*([0-9.eE+-]+)", ln)
        out[it] = {"loss": ml.group(1) if ml else None, "lr": mr.group(1) if mr else None}
    return out
a1 = parse(base / "A1_base/logs/node3.log")
n1 = parse(base / "N1_legacy_isolated/logs/node3.log")
a30_p = Path(r"A30_PLACEHOLDER")
a30 = parse(a30_p) if a30_p.is_file() else {}
rows = []
for k in [1,2,3,4,5,6,10,20,29,30]:
    if k in a1 and k in n1:
        rows.append({"it": k, "a1": a1[k], "n1": n1[k], "loss_eq": a1[k]["loss"] == n1[k]["loss"], "lr_eq": a1[k]["lr"] == n1[k]["lr"]})
exact_loss = [k for k in sorted(set(a1)&set(n1)) if a1[k]["loss"] == n1[k]["loss"]]
exact_lr = [k for k in sorted(set(a1)&set(n1)) if a1[k]["lr"] == n1[k]["lr"]]
a30_mm = [k for k in sorted(set(a30)&set(n1)) if a30[k]["loss"] != n1[k]["loss"]]
a30_lr_mm = [k for k in sorted(set(a30)&set(n1)) if a30[k]["lr"] != n1[k]["lr"]]
max_rel = 0.0
for k in sorted(set(a1)&set(n1)):
    x, y = float(a1[k]["loss"]), float(n1[k]["loss"])
    rel = abs(x - y) / max(abs(x), 1e-12)
    if rel > max_rel: max_rel = rel
print("BCMP")
print(json.dumps({"n_cmp": len(set(a1)&set(n1)), "loss_eq_steps": exact_loss, "lr_eq_steps": exact_lr, "max_loss_rel": round(max_rel, 6), "vs_a30_n": len(set(a30)&set(n1)), "vs_a30_loss_mm": len(a30_mm), "vs_a30_lr_mm": len(a30_lr_mm), "sample": rows}))
print("ECMP")
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]
    code = REMOTE.replace("BASE_PLACEHOLDER", args["run_root"]).replace("A30_PLACEHOLDER", args["a30_log"])
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", "python3 -B -"], input=code.encode("utf-8"), capture_output=True, text=False, timeout=30)
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BCMP\n" in so and "ECMP" in so:
        sys.stdout.write(so.split("BCMP\n", 1)[1].split("ECMP", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "tail": so[-200:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
