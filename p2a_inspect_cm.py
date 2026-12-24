#!/usr/bin/env python3
"""Generic silent inspector for CMake RDMA/verbs.h, SOC_TYPE, and wheel builder flags."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

INSPECT_PY = """import json, subprocess, sys
from pathlib import Path
src = Path(sys.argv[1]) / "src"
dk = (src / "diagnostics/kernels/CMakeLists.txt").read_text(encoding="utf-8", errors="replace") if (src / "diagnostics/kernels/CMakeLists.txt").is_file() else ""
rdma_hits = []
for cm in sorted(src.rglob("CMakeLists.txt")):
    txt = cm.read_text(encoding="utf-8", errors="replace")
    for i, l in enumerate(txt.splitlines()):
        if any(k in l for k in ("verbs.h", "TILEXR_RDMA", "HAVE_IBVERBS", "HAVE_VERBS", "RDMA_ENABLED", "TILEXR_ENABLE_RDMA", "ibverbs", "CMAKE_INSTALL_RPATH", "ORIGIN")):
            rdma_hits.append(f"{cm.relative_to(src)}:{i+1}: {l.strip()[:120]}")
bsw = (src / "scripts/build_straggler_wheel.py").read_text(encoding="utf-8", errors="replace")
bsw_args = [l.strip()[:120] for l in bsw.splitlines() if "add_argument" in l or "def _check_elf" in l or "RPATH" in l][:20]
def run(c, t=12):
    try:
        r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
        return (r.stdout or "").strip()
    except Exception as ex:
        return str(ex)
verbs_find = run("find /usr /opt /home/ma-user /mnt/sfsturbo/tilexr/shared -maxdepth 5 -name 'verbs.h' 2>/dev/null | head -n 15")
rpm_rdma = run("rpm -qa 2>/dev/null | grep -iE 'rdma|verbs|ibv|hrn5' | head -n 20")
third_p = run("find /mnt/sfsturbo/tilexr/shared /usr/include -maxdepth 3 \\\\( -iname '*spdlog*' -o -iname '*picojson*' -o -iname '*verbs*' \\\\) 2>/dev/null | head -n 20")
print("BC2")
print(json.dumps({
    "diag_kernels_cm": dk[:1600],
    "rdma_hits": rdma_hits[:30],
    "bsw_args": bsw_args,
    "verbs_find": verbs_find.splitlines(),
    "rpm_rdma": rpm_rdma.splitlines(),
    "third_p": third_p.splitlines(),
    "src_3rdparty": sorted(p.name for p in (src / "3rdparty").iterdir()) if (src / "3rdparty").is_dir() else [],
}))
print("EC2")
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
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}",
        ]
        r = subprocess.run(
            [ssh_bin] + opts + [f"python3 -B - {shlex.quote(args['remote_ws'])}"],
            input=INSPECT_PY.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BC2\n" in so and "EC2" in so:
            sys.stdout.write(so.split("BC2\n", 1)[1].split("EC2", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
