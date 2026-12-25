#!/usr/bin/env python3
"""Generic read-only diagnostic inspecting logs, capture dir, and torchrun launch path of a cross-job run."""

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

DIAG_PY = r'''import json, os, subprocess, sys
from pathlib import Path

rdir = Path(sys.argv[1])
tmp_root = Path(sys.argv[2])
ldir = rdir / "logs"
cdir = rdir / "capture"
py_dir = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin"
out = {
    "rdir_exists": rdir.exists(),
    "logs_ls": [(p.name, p.stat().st_size) for p in sorted(ldir.iterdir())] if ldir.is_dir() else [],
    "cap_ls": sorted(p.name for p in cdir.iterdir())[:16] if cdir.is_dir() else [],
    "torchrun_exists": os.path.isfile(f"{py_dir}/torchrun"),
    "torchrun_shebang": Path(f"{py_dir}/torchrun").read_text(errors="replace").splitlines()[0] if os.path.isfile(f"{py_dir}/torchrun") else "",
    "logs_head": {},
    "local_tmp_ls": sorted(os.listdir(tmp_root))[:12] if tmp_root.is_dir() else [],
}
if ldir.is_dir():
    for p in sorted(ldir.glob("node*.log")):
        t = p.read_text(encoding="utf-8", errors="replace")
        out["logs_head"][p.name] = t[-800:]

# Quick single-process dry run of run_gloo_xsp script existence & import check
lp = tmp_root / "run_gloo_xsp_gloo_xsp_n0.py"
out["lp_exists"] = lp.is_file()
out["lp_head"] = lp.read_text(errors="replace")[:300] if lp.is_file() else ""
out["ts_check"] = subprocess.run(
    [f"{py_dir}/python3.11", "-B", "-c", "import tilexr_straggler; print(dir(tilexr_straggler))"],
    capture_output=True, text=True, timeout=15
).stdout.strip()[:240]
r_t = subprocess.run(["bash", "-c", f"ls -la {ldir}; {py_dir}/torchrun --help | head -n 3"], capture_output=True, text=True, timeout=15)
out["torchrun_test"] = {"rc": r_t.returncode, "out": (r_t.stdout or "")[-250:], "err": (r_t.stderr or "")[-250:]}

# Check plog dir on worker-0 for any native failure clue!
plog_root = tmp_root / "plog"
if plog_root.is_dir():
    plogs = sorted(str(p) for p in plog_root.rglob("*.log"))[-6:]
    out["plogs"] = plogs

# Two-rank direct repro on worker-0 (with file output so TimeoutExpired still reveals partial stdout/stderr)
plib = subprocess.run([f"{py_dir}/tilexr-straggler", "probe-lib"], capture_output=True, text=True, timeout=15).stdout.strip()
env0 = (ldir / "env0.txt").read_text(errors="replace") if (ldir / "env0.txt").is_file() else ""
out["env0_txt"] = env0
out["plib"] = plib
repro_log = tmp_root / "repro2.log"
repro_sh = (
    "set -u\n"
    "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true\n"
    f"export PATH={py_dir}:$PATH\n"
    "export GLOO_SOCKET_IFNAME=eth0\n"
    "export PYTHONUNBUFFERED=1\n"
    f"export LD_PRELOAD={plib!r}\n"
    "export TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS=2\n"
    "export RANK_TABLE_FILE=/user/config/jobstart_hccl.json\n"
    f"rm -rf {tmp_root}/repro_cap {repro_log}\n"
    f"timeout -k 3 25 {py_dir}/torchrun --standalone --nproc_per_node=2 {lp} {tmp_root}/repro_cap >{repro_log} 2>&1\n"
    "echo REPRO_RC=$?\n"
)
try:
    rr = subprocess.run(["bash", "-c", repro_sh], capture_output=True, text=True, timeout=30)
    out["repro_rc"] = rr.returncode
    out["repro_out"] = (rr.stdout or "")[-400:]
    out["repro_err"] = (rr.stderr or "")[-400:]
except subprocess.TimeoutExpired:
    out["repro_rc"] = "TIMEOUT"
out["repro_log"] = repro_log.read_text(encoding="utf-8", errors="replace")[-2400:] if repro_log.is_file() else "MISSING"
# Also check exact line that failed in p2a-027-xsp32p-gloo-r3 using direct python -B -c check for training_session error
out["cap_ls_repro"] = sorted(p.name for p in (tmp_root / "repro_cap").iterdir())[:8] if (tmp_root / "repro_cap").is_dir() else []
print("BDG")
print(json.dumps(out))
print("EDG")
'''


def _clean(text: object, limit: int = 500) -> str:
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
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}", f"python3 -B - '{args['rdir']}' '{args['tmp_root']}'",
        ]
        r = subprocess.run(cmd, input=DIAG_PY.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BDG\n" in so and "EDG" in so:
            sys.stdout.write(so.split("BDG\n", 1)[1].split("EDG", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
