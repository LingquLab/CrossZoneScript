#!/usr/bin/env python3
"""v0.2.12 (9785e305) Step 1b: standalone build of orig PR #297 collectives (not bundled in wheel) for Gate A A/B."""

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

REMOTE_PY = r"""import base64, hashlib, json, os, re, shutil, subprocess, sys, tarfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
base = Path(cfg["tmp_base"])
tgz = Path(cfg["tmp_tgz"])
sfs_verbs = Path(cfg["sfs_verbs"])
sfs_drv = Path(cfg["sfs_drv"])
stage_dir = Path(cfg["sfs_stage_dir"])
verbs_inc = sfs_verbs / "usr/include"
ibv_ext_dir = sfs_drv / "include"

src, bld, inst = base / "src", base / "bld", base / "inst"
for d in (src, bld, inst):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

def run_sh(cmd, t=420):
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=t)

env_prefix = (
    "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || "
    "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true; "
    f"export ASCEND_DRIVER_PATH={str(sfs_drv)!r}; "
)
gen_args = ["-G", "Ninja"] if shutil.which("ninja") else []
cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src)), "-B", repr(str(bld)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    f"-DCMAKE_CXX_FLAGS={('-I' + str(verbs_inc))!r}",
    f"-DCMAKE_REQUIRED_INCLUDES={str(verbs_inc)!r}",
    f"-DTILEXR_IBV_EXTEND_INCLUDE={str(ibv_ext_dir)!r}",
    "-DTILEXR_BUILD_DIAGNOSTICS=ON",
    "-DTILEXR_BUILD_COLLECTIVES=ON",
    "-DTILEXR_BUILD_RDMA=ON",
    "-DTILEXR_BUILD_RESIDENT_LINK=OFF",
    "-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT",
    "-DTILEXR_COLLECTIVES_AICORE_ARCH=dav-c310-vec",
    "-DTILEXR_BUILD_UNITEST=OFF",
    "-DTILEXR_BUILD_EP=OFF",
    "-DTILEXR_BUILD_RELAY=OFF",
    "-DTILEXR_BUILD_ELASTIC_MEMORY=OFF",
    "-DTILEXR_BUILD_MOONEP=OFF",
    "-DTILEXR_BUILD_MOONEP_PLANNER=OFF",
    "-DTILEXR_BUILD_TESTS=OFF",
    f"-DCMAKE_INSTALL_PREFIX={str(inst)!r}",
])
rc_cfg = run_sh(cfg_cmd, t=180)
out = {
    "cfg_rc": rc_cfg.returncode,
    "cfg_lines": [l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines() if any(k in l.lower() for k in ("collectives", "alltoall", "dav-", "verbs", "ibv", "rdma", "error"))][:18],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1200:]
    print("BO297"); print(json.dumps(out)); print("EO297"); sys.exit(0)

cache_txt = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
out["cache_lines"] = [l.strip() for l in cache_txt.splitlines() if any(k in l for k in ("TILEXR_HAVE_IBV", "TILEXR_BUILD_COLLECTIVES:", "TILEXR_COLLECTIVES_AICORE_ARCH:", "TILEXR_BUILD_RDMA:", "TILEXR_BUILD_RESIDENT_LINK:"))]
out["have_ibverbs"] = ("TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in cache_txt)
out["collectives_on"] = ("TILEXR_BUILD_COLLECTIVES:BOOL=ON" in cache_txt)

ncpu = max(8, min(32, os.cpu_count() or 16))
rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel {ncpu}", t=600)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1600:]
    print("BO297"); print(json.dumps(out)); print("EO297"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-800:]
    print("BO297"); print(json.dumps(out)); print("EO297"); sys.exit(0)

# Stage full install tree cleanly to SFS gatea-orig297 via atomic swap (preserves lib/share relative paths)
tmp_stage = stage_dir.parent / (stage_dir.name + ".tmp")
if tmp_stage.exists():
    shutil.rmtree(tmp_stage)
shutil.copytree(inst, tmp_stage, symlinks=True)
wanted = ("libtilexr-collectives.so", "libtile-comm.so", "libtilexr-diagnostics.so", "tilexr_alltoall_a5_kernel.o", "tilexr_alltoall_a5_kernel_128.o", "tilexr_collectives_op.o")
found = {}
for p in sorted(tmp_stage.rglob("*")):
    if p.is_file() and p.name in wanted:
        info = {"size": p.stat().st_size, "sha12": hashlib.sha256(p.read_bytes()).hexdigest()[:12], "rel": str(p.relative_to(tmp_stage))}
        if p.name == "libtilexr-collectives.so":
            nm = run_sh(f"nm -D --defined-only {str(p)!r}", t=20).stdout
            info["has_TileXRAllToAll"] = bool(re.search(r"\bTileXRAllToAll\b", nm))
            info["has_TileXRCheckA5AllToAll"] = bool(re.search(r"\bTileXRCheckA5AllToAll\b", nm))
        found[p.name] = info
if stage_dir.exists():
    shutil.rmtree(stage_dir)
os.replace(tmp_stage, stage_dir)

out["stage_dir"] = str(stage_dir)
out["artifacts"] = found
so_hits = list(stage_dir.rglob("libtilexr-collectives.so"))
if so_hits:
    so_c = so_hits[0]
    ldd_r = run_sh(env_prefix + f"export LD_LIBRARY_PATH={str(so_c.parent)!r}:$LD_LIBRARY_PATH; ldd {str(so_c)!r}", t=20).stdout
    out["collectives_ldd_missing"] = [l.strip() for l in ldd_r.splitlines() if "not found" in l]
    out["collectives_needed"] = [l.strip() for l in run_sh(f"readelf -d {str(so_c)!r}", t=15).stdout.splitlines() if "NEEDED" in l or "PATH" in l]
print("BO297"); print(json.dumps(out)); print("EO297")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
        "-o", "LogLevel=ERROR",
    ]
    c_ssh = [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}"]
    cfg_b64 = base64.b64encode(json.dumps({
        "tmp_base": args["tmp_base"], "tmp_tgz": args["tmp_tgz"],
        "sfs_verbs": args["sfs_verbs"], "sfs_drv": args["sfs_drv"],
        "sfs_stage_dir": args["sfs_stage_dir"],
    }).encode("utf-8")).decode("ascii")
    rb = subprocess.run(c_ssh + [f"{args['python_bin']} -B - {cfg_b64}"], input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=840, creationflags=NO_WIN)
    so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BO297\n" in so and "EO297" in so:
        sys.stdout.write(so.split("BO297\n", 1)[1].split("EO297", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
