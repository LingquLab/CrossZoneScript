#!/usr/bin/env python3
"""Generic silent CPU-only check for infiniband/verbs.h, diagnostics kernel SOC_TYPE, and 3rdparty."""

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

C_PY = """import json, subprocess, sys
from pathlib import Path
src = Path(sys.argv[1]) / "src"
dk = (src / "src/diagnostics/kernels/CMakeLists.txt").read_text(encoding="utf-8", errors="replace") if (src / "src/diagnostics/kernels/CMakeLists.txt").is_file() else ""
p_js = sorted(p.name for p in (src / "3rdparty/picojson").iterdir()) if (src / "3rdparty/picojson").is_dir() else []
sp = sorted(p.name for p in (src / "3rdparty/spdlog").iterdir()) if (src / "3rdparty/spdlog").is_dir() else []
# Read src/comm/CMakeLists.txt lines around RPATH and RDMA
comm_cm = (src / "src/comm/CMakeLists.txt").read_text(encoding="utf-8", errors="replace").splitlines()
comm_rdma = [f"{i+1}: {l}" for i, l in enumerate(comm_cm) if any(k in l for k in ("RPATH", "IBVERBS", "RDMA", "verbs", "ORIGIN", "tile-comm"))][:30]
# Check if verbs.h or rdma-core-devel exists anywhere on NFS/root
def run(c, t=10):
    try:
        r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
        return (r.stdout or "").strip()
    except Exception as ex:
        return str(ex)
sh_v = run("find /mnt/sfsturbo/tilexr /root /home/ma-user /usr/local -name 'verbs.h' 2>/dev/null | head -n 10")
sh_rpms = run("rpm -qa 2>/dev/null | grep -iE 'rdma-core|libibverbs|infiniband|mlx' | head -n 15")
# Check build hints in scripts/build_straggler_wheel.py
bsw_tail = (src / "scripts/build_straggler_wheel.py").read_text(encoding="utf-8", errors="replace")[-1200:]
# Check libtile-comm.so of 0.2.6 installed on worker-0 for RDMA markers
try:
    import tilexr_straggler as _tx
    _pb = (Path(_tx.__file__).parent / "lib/libtile-comm.so").read_bytes()
    v26_chk = f"{b'ibv_reg_mr' in _pb} {b'Host NDR' in _pb} {len(_pb)}"
except Exception as _ex:
    v26_chk = str(_ex)
print("BC3")
print(json.dumps({
    "diag_kernels_cm": dk[:1600],
    "picojson": p_js[:10],
    "spdlog": sp[:10],
    "comm_rdma": comm_rdma,
    "sh_verbs": sh_v.splitlines()[-10:],
    "sh_rpms": sh_rpms.splitlines()[-10:],
    "v26_comm_rdma": v26_chk,
    "bsw_rpath": [l.strip() for l in (src / "scripts/build_straggler_wheel.py").read_text().splitlines() if "patchelf" in l or "rpath" in l.lower() or "ORIGIN" in l][:15],
}))
print("EC3")
"""

P_PY = """import json, shutil, subprocess
from pathlib import Path
def run(c, t=8):
    r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
    return (r.stdout or "").strip()
print("BP3")
print(json.dumps({
    "verbs_h": Path("/usr/include/infiniband/verbs.h").is_file(),
    "find_verbs": run("find /usr/include /usr/local /home/ma-user/work -maxdepth 5 -name 'verbs.h' 2>/dev/null | head -n 10").splitlines(),
    "cmake": shutil.which("cmake") or "",
    "gxx": shutil.which("g++") or "",
    "patchelf": shutil.which("patchelf") or "",
    "cann922": Path("/usr/local/Ascend/cann-9.2.2").is_dir(),
    "rpm_rdma": run("rpm -qa 2>/dev/null | grep -iE 'rdma-core|libibverbs|infiniband' | head -n 10").splitlines(),
    "spdlog_pico_nfs": run("find /home/ma-user/work -maxdepth 3 \\\\( -iname '*spdlog*' -o -iname '*picojson*' -o -iname '*verbs*' \\\\) 2>/dev/null | head -n 10").splitlines(),
}))
print("EP3")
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
        rc = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", f"python3 -B - {shlex.quote(args['remote_ws'])}"],
            input=C_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN,
        )
        so = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["cluster"] = json.loads(so.split("BC3\n", 1)[1].split("EC3", 1)[0].strip()) if "BC3\n" in so and "EC3" in so else {"rc": rc.returncode, "err": _clean(rc.stderr.decode("utf-8", "replace"), 250)}
        if args.get("peer_port"):
            rp = subprocess.run(
                [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
                input=P_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN,
            )
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            res["peer"] = json.loads(pso.split("BP3\n", 1)[1].split("EP3", 1)[0].strip()) if "BP3\n" in pso and "EP3" in pso else {"rc": rp.returncode}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
