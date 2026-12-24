#!/usr/bin/env python3
"""Generic silent CPU-only probe for RDMA verbs.h, picojson/spdlog assets, and CMake configure check."""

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

C_PY = """import json, shutil, subprocess, sys
from pathlib import Path
ws = Path(sys.argv[1])
src = ws / "src"
bld = Path(sys.argv[2])
def run(c, t=20):
    try:
        r = subprocess.run(["bash", "-lc", c], capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as ex:
        return -1, "", str(ex)
_, sh_ls, _ = run("ls -la /mnt/sfsturbo/tilexr/shared /mnt/sfsturbo/tilexr/shared/* 2>&1 | head -n 30")
_, ib_ls, _ = run("ls -la /usr/include/infiniband/ 2>&1 | head -n 15")
_, repos, _ = run("ls -la /etc/yum.repos.d/ 2>&1 | head -n 15")
# Test cmake configure with SOC_TYPE=Ascend950DT
gen = "-G Ninja" if shutil.which("ninja") else ""
rc_c, out_c, err_c = run(
    f"source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
    f"cmake -S {str(src)!r} -B {str(bld)!r} {gen} -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_STANDARD=14 "
    "-DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT "
    "-DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_TESTS=OFF",
    t=60,
)
print("BPD")
print(json.dumps({
    "shared_ls": sh_ls[-600:], "ib_ls": ib_ls[-300:], "repos": repos[-400:],
    "cmake_rc": rc_c, "cmake_tail": (out_c + "\\n" + err_c)[-1200:],
}))
print("EPD")
"""

P_PY = """import json, shutil, subprocess
from pathlib import Path
def run(c, t=8):
    r = subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=t)
    return (r.stdout or "").strip()
print("BPP")
print(json.dumps({
    "verbs_h": Path("/usr/include/infiniband/verbs.h").is_file(),
    "ib_ls": run("ls -la /usr/include/infiniband/ 2>&1 | head -n 15")[-300:],
    "assets_ls": run("ls -la /home/ma-user/work/tilexr-278-d1bce71b-wheel021-20261220/assets/ 2>&1")[-400:],
    "cmake": shutil.which("cmake") or "",
    "gxx": shutil.which("g++") or "",
    "ninja": shutil.which("ninja") or "",
    "patchelf": shutil.which("patchelf") or "",
    "cann922": Path("/usr/local/Ascend/cann-9.2.2").is_dir(),
    "work_builds": run("ls -la /home/ma-user/work/ 2>&1 | grep tilexr | head -n 20")[-500:],
}))
print("EPP")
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
            [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", f"python3 -B - {shlex.quote(args['remote_ws'])} {shlex.quote(args['remote_bld'])}"],
            input=C_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN,
        )
        so = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["cluster"] = json.loads(so.split("BPD\n", 1)[1].split("EPD", 1)[0].strip()) if "BPD\n" in so and "EPD" in so else {"rc": rc.returncode, "err": _clean(rc.stderr.decode("utf-8", "replace"), 300)}
        rp = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
            input=P_PY.encode("utf-8"), capture_output=True, timeout=35, creationflags=NO_WIN,
        )
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BPP\n", 1)[1].split("EPP", 1)[0].strip()) if "BPP\n" in pso and "EPP" in pso else {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 300)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
