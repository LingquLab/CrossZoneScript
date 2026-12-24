#!/usr/bin/env python3
"""Generic silent read-only check for where infiniband/verbs.h was supplied in prior v026 build."""

from __future__ import annotations

import argparse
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

P_PY = """import json, subprocess
from pathlib import Path
def run(c, t=8):
    r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
    return (r.stdout or "").strip()
hits = run("find /home/ma-user/work -maxdepth 4 \\\\( -name 'verbs.h' -o -name 'rdma-core*' -o -name 'CMakeCache.txt' -o -name '*build*.sh' -o -name '*build*.log' \\\\) 2>/dev/null | head -n 30")
ib_caches = []
for line in hits.splitlines():
    if line.endswith("CMakeCache.txt"):
        txt = Path(line).read_text(encoding="utf-8", errors="replace")
        for l in txt.splitlines():
            if any(k in l for k in ("IBVERBS", "VERBS", "RDMA", "CMAKE_CXX_FLAGS", "CMAKE_PREFIX_PATH", "TILEXR_SOC", "DIAGNOSTICS_SOC", "DISABLE_SPDLOG", "ORIGIN")):
                ib_caches.append(f"{line}: {l[:120]}")
print("BVH")
print(json.dumps({"hits": hits.splitlines()[:25], "ib_caches": ib_caches[:30]}))
print("EVH")
"""

C_PY = """import json, subprocess
from pathlib import Path
def run(c, t=8):
    r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
    return (r.stdout or "").strip()
# Check yum/dnf repo availability for rdma-core-devel (read-only)
rep = run("dnf list --available rdma-core-devel 2>&1 | tail -n 10; echo ---; yum -q search rdma-core 2>&1 | head -n 10", t=15)
print("BCV")
print(json.dumps({"repo_rdma": rep[-500:]}))
print("ECV")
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
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        res = {}
        # Check green build/ dir listing
        gb = Path(args["green_build_root"])
        if gb.is_dir():
            res["green_build_dirs"] = sorted(p.name for p in gb.iterdir())[:25]
            res["green_rdma_hits"] = [
                str(p.relative_to(gb))
                for p in gb.rglob("*")
                if p.is_file() and any(k in p.name.lower() for k in ("verbs", "rdma", "cache", "build", "spdlog"))
            ][:20]
        rp = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
            input=P_PY.encode("utf-8"), capture_output=True, timeout=35, creationflags=NO_WIN,
        )
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BVH\n", 1)[1].split("EVH", 1)[0].strip()) if "BVH\n" in pso and "EVH" in pso else {"rc": rp.returncode}
        rc = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", "python3 -B -"],
            input=C_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN,
        )
        cso = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["cluster"] = json.loads(cso.split("BCV\n", 1)[1].split("ECV", 1)[0].strip()) if "BCV\n" in cso and "ECV" in cso else {"rc": rc.returncode}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
