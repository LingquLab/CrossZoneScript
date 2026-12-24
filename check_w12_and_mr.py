#!/usr/bin/env python3
"""Generic silent-SSH probe for worker-0 status, idle high-worker SSH mesh, and GPTFromMRDataset schema."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_MESH = """import json, os, subprocess
has_k = os.path.isfile("/root/.ssh/id_rsa")
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
reach = {}
for ip in PEERS:
    r = subprocess.run(
        ["ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(WPORT),
         "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
         "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
         f"root@{ip}", "echo OK"],
        capture_output=True, text=True, timeout=15,
    )
    reach[ip] = (r.returncode == 0 and "OK" in (r.stdout or ""))
print("BM")
print(json.dumps({"has_k": has_k, "idle": idle, "reach": reach}))
print("EM")
"""

REMOTE_MAIN = """import base64, json, subprocess
from pathlib import Path
cfg = json.loads(base64.b64decode(CFG_B64).decode("utf-8"))
psrc = Path(cfg["psrc"])
cand = cfg["cand_ips"]
wport = int(cfg["wport"])
s0 = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
w0_busy = [l.strip()[:100] for l in s0.splitlines() if "full" in l.lower() or "python" in l.lower() or "NA" in l][:8]
w0_idle = sum(1 for l in s0.splitlines() if "No running processes found in NPU" in l)
mr = (psrc / "PanGu/data_pipeline/gpt_from_mr_dataset.py").read_text(encoding="utf-8", errors="replace").splitlines()
mr_snip = "\\n".join(f"{i+1}: {mr[i]}" for i in range(0, min(len(mr), 115)))[:3600]
mesh_py = f"PEERS={cand[1:]!r}\\nWPORT={wport}\\n" + base64.b64decode(MESH_B64).decode("utf-8")
av = [
    "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(wport),
    "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
    f"root@{cand[0]}", "python3 -B -",
]
rm = subprocess.run(av, input=mesh_py, capture_output=True, text=True, timeout=45)
so = (rm.stdout or "").replace("\\r", "")
if "BM\\n" in so and "EM" in so:
    mesh = json.loads(so.split("BM\\n", 1)[1].split("EM", 1)[0].strip())
else:
    mesh = {"rc": rm.returncode, "err": (rm.stderr or "")[-200:]}
out = {"w0_idle": w0_idle, "w0_busy": w0_busy, "c0_mesh": mesh, "mr_snip": mr_snip, "mr_len": len(mr)}
print("BEGIN_CW")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_CW")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        argv = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}", "python3 -B -",
        ]
        cfg_b64 = base64.b64encode(json.dumps({
            "psrc": args["psrc"],
            "cand_ips": args["cand_ips"],
            "wport": int(args.get("wport", 2222)),
        }).encode("utf-8")).decode("ascii")
        mesh_b64 = base64.b64encode(REMOTE_MESH.encode("utf-8")).decode("ascii")
        code = f"CFG_B64={cfg_b64!r}\nMESH_B64={mesh_b64!r}\n" + REMOTE_MAIN
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=70, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_CW" in so and "END_CW" in so:
            sys.stdout.write(so.split("BEGIN_CW", 1)[1].split("END_CW", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
