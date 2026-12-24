#!/usr/bin/env python3
"""Generic silent-SSH diagnostic for peer HCCP -259 CQ error, ulimits, uverbs perms, and CANN versions."""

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

HOST_CHECK_PY = """import json, os, subprocess, sys
from pathlib import Path
plog_dir = Path(sys.argv[1])
def run(cmd, t=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as ex:
        return -1, "", str(ex)

_, id_out, _ = run(["id"])
_, ul_out, _ = run(["bash", "-lc", "ulimit -l; ulimit -n; ulimit -a | grep -E 'locked|open files|virtual|stack'"])
_, dev_out, _ = run(["bash", "-lc", "ls -la /dev/infiniband/ 2>&1"])
_, ibv_out, ibv_err = run(["bash", "-lc", "IBV_DRIVERS=$(ls /host-lib64/libhrn5-rdmav*.so /usr/host-lib64/libhrn5-rdmav*.so 2>/dev/null | head -n1); echo DRV=$IBV_DRIVERS; ibv_devinfo -d hrn5_0 2>&1 | head -n 25"])
_, drv_ver, _ = run(["bash", "-lc", "cat /usr/local/Ascend/driver/version.info 2>/dev/null | head -n 6; cat /usr/local/Ascend/cann-9.2.2/ascend_toolkit_install.info 2>/dev/null | head -n 4"])
_, c_env, _ = run(["bash", "-lc", "ls -ld /usr/local/Ascend/ascend-toolkit /usr/local/Ascend/cann-* 2>&1"])
# Grab exact plog lines before RsDrvCreateCqWithChannel / CreateChannels
plog_ctx = []
if plog_dir.is_dir():
    for fp in sorted(plog_dir.rglob("*.log")):
        ls = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, l in enumerate(ls):
            if "RsDrvCreateCqWithChannel" in l or "ibv create" in l or "HrtRaCreateCq" in l or "HCCP" in l:
                plog_ctx = [f"{j}: {ls[j][:200]}" for j in range(max(0, i-10), min(len(ls), i+5))]
                break
        if plog_ctx:
            break
# Check existing /etc/hccn.conf or hccn_tool or libhrn5 ldd
_, h_ver, _ = run(["bash", "-lc", "strings /host-lib64/libhrn5-rdmav*.so /usr/host-lib64/libhrn5-rdmav*.so 2>/dev/null | grep -i -E '25\\.|26\\.|v100|hrn5' | head -n 8"])
_, rdma_ls, _ = run(["bash", "-lc", "ls -la /host-lib64/libhrn5* /usr/host-lib64/libhrn5* 2>&1"])
# Check single-node python test: open ibv_context + alloc_pd + create_cq via ctypes on hrn5_0
ibv_test = run(["bash", "-lc", "python3 -B -c \\"import ctypes, glob, os; d=glob.glob('/host-lib64/libhrn5-rdmav*.so')+glob.glob('/usr/host-lib64/libhrn5-rdmav*.so'); print('DRVS', d)\\""])[1]
print("BCQ")
print(json.dumps({
    "host": os.uname().nodename, "id": id_out, "ulimit": ul_out, "dev_ib": dev_out[:500],
    "ibv": ibv_out[:600], "ibv_err": ibv_err[:200], "drv_ver": drv_ver[:300],
    "ascend_dirs": c_env[:400], "rdma_ls": rdma_ls[:300], "plog_ctx": plog_ctx[:16],
}))
print("ECQ")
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
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        w_ip = args["worker_ip"]
        wport = int(args.get("wport", 2222))
        wcmd = f"ssh -F none -T -i /root/.ssh/id_rsa -p {wport} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=10 -o LogLevel=ERROR root@{w_ip} {shlex.quote('python3 -B - ' + shlex.quote(args['c_plog']))}"
        res = {}
        rc = subprocess.run(c_ssh + [wcmd], input=HOST_CHECK_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        cso = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["cluster"] = json.loads(cso.split("BCQ\n", 1)[1].split("ECQ", 1)[0].strip()) if "BCQ\n" in cso and "ECQ" in cso else {"rc": rc.returncode, "err": _clean(rc.stderr.decode("utf-8", "replace"), 250)}
        rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(args['p_plog'])}"], input=HOST_CHECK_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BCQ\n", 1)[1].split("ECQ", 1)[0].strip()) if "BCQ\n" in pso and "ECQ" in pso else {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 250)}
        # Also test direct HCCP-free check: can peer run single-node 2P HCCL under cann-9.2.2? And test p->w TCP waiting 4s!
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
