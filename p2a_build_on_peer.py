#!/usr/bin/env python3
"""Generic silent CPU-only builder: compile Phase 2A Release + wheel 0.2.7 with verbs-sdk, audit, archive to green & upload to cluster."""

from __future__ import annotations

import argparse
import base64
import hashlib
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

PEER_BUILD_PY = """import base64, hashlib, json, os, re, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tgz = Path(cfg["tgz"])
base = Path(cfg["base"])
src = base / "src"
bld = base / "bld"
inst = base / "inst"
dist = base / "dist"
for d in (src, bld, inst, dist):
    if d.exists(): shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

# Read reference CMakeCache for exact verbs-sdk path and prior TILEXR_/CMAKE_ settings
ref_cache = Path(cfg["ref_cache"])
verbs_inc = ""
ibv_ext = ""
ref_flags = []
if ref_cache.is_file():
    for ln in ref_cache.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("CMAKE_CXX_FLAGS:STRING="):
            m = re.search(r"-I([^\\s]+verbs-sdk[^\\s]*)", ln)
            if m:
                verbs_inc = m.group(1)
        if ln.startswith("TILEXR_IBV_EXTEND_INCLUDE:PATH="):
            ibv_ext = ln.split("=", 1)[1].strip()
        if any(ln.startswith(k) for k in ("TILEXR_", "CMAKE_BUILD_TYPE:", "CMAKE_CXX_STANDARD:", "CMAKE_CXX_FLAGS:STRING=", "TILEXR_IBV_EXTEND_INCLUDE", "ASCEND_DRIVER")):
            ref_flags.append(ln[:160])

verbs_ok = bool(verbs_inc) and (Path(verbs_inc) / "infiniband/verbs.h").is_file()
if not verbs_ok:
    print("BBP")
    print(json.dumps({"aborted": "verbs_sdk_missing", "verbs_inc": verbs_inc, "ref_flags": ref_flags[:20]}))
    print("EBP")
    sys.exit(0)

def run_sh(cmd, t=300):
    return subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)

# Create user-writable ASCEND_DRIVER_PATH shim if /usr/local/Ascend/driver/kernel/inc is unreadable
shim = base / "driver_shim"
drv_export = ""
if not os.access("/usr/local/Ascend/driver/kernel/inc", os.R_OK):
    if shim.exists(): shutil.rmtree(shim)
    (shim / "kernel").mkdir(parents=True, exist_ok=True)
    os.symlink("/usr/local/Ascend/driver/lib64", shim / "lib64")
    cann_drv_inc = "/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver"
    if Path(cann_drv_inc).is_dir():
        os.symlink(cann_drv_inc, shim / "kernel/inc")
        drv_export = f"export ASCEND_DRIVER_PATH={str(shim)!r}; "

env_prefix = "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; " + drv_export
gen_args = ["-G", "Ninja"] if shutil.which("ninja") else []
extra_ibv = [f"-DTILEXR_IBV_EXTEND_INCLUDE={ibv_ext!r}"] if (ibv_ext and Path(ibv_ext).is_dir()) else []
cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src)), "-B", repr(str(bld)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    f"-DCMAKE_CXX_FLAGS={('-I' + verbs_inc)!r}",
    f"-DCMAKE_REQUIRED_INCLUDES={verbs_inc!r}",
    *extra_ibv,
    "-DTILEXR_BUILD_DIAGNOSTICS=ON",
    "-DTILEXR_BUILD_RDMA=ON",
    "-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT",
    "-DTILEXR_BUILD_UNITEST=OFF",
    "-DTILEXR_BUILD_EP=OFF",
    "-DTILEXR_BUILD_COLLECTIVES=OFF",
    "-DTILEXR_BUILD_RELAY=OFF",
    "-DTILEXR_BUILD_ELASTIC_MEMORY=OFF",
    "-DTILEXR_BUILD_MOONEP=OFF",
    "-DTILEXR_BUILD_MOONEP_PLANNER=OFF",
    "-DTILEXR_BUILD_TESTS=OFF",
    f"-DCMAKE_INSTALL_PREFIX={str(inst)!r}",
])
rc_cfg = run_sh(cfg_cmd, t=180)
out = {
    "verbs_inc": verbs_inc,
    "ref_flags": ref_flags[:20],
    "cfg_rc": rc_cfg.returncode,
    "cfg_ibv_line": [l.strip() for l in ((rc_cfg.stdout or "") + "\\n" + (rc_cfg.stderr or "")).splitlines() if "verbs" in l.lower() or "rdma" in l.lower() or "soc " in l.lower() or "error" in l.lower()][:15],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\\n" + (rc_cfg.stderr or ""))[-1200:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

# Confirm TILEXR_HAVE_IBVERBS_HEADER in generated cache
gen_cache = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
have_hdr = "TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in gen_cache
out["have_ibverbs_header"] = have_hdr
if not have_hdr:
    out["aborted"] = "ibverbs_header_not_detected"
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel 32", t=420)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\\n" + (rc_bld.stderr or ""))[-1500:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\\n" + (rc_ins.stderr or ""))[-800:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_whl = run_sh(env_prefix + f"python3 {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version 0.2.7", t=120)
out["whl_rc"] = rc_whl.returncode
out["whl_tail"] = ((rc_whl.stdout or "") + "\\n" + (rc_whl.stderr or ""))[-600:]
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
unp = base / "unp"
if unp.exists(): shutil.rmtree(unp)
with zipfile.ZipFile(whl, "r") as zf:
    names = sorted(zf.namelist())
    zf.extractall(unp)
    meta_name = next(n for n in names if n.endswith(".dist-info/METADATA"))
    meta_txt = zf.read(meta_name).decode("utf-8", "replace")

lib_dir = unp / "tilexr_straggler" / "lib"
so_audit = {}
ld_env = env_prefix + f"export LD_LIBRARY_PATH={str(lib_dir)!r}:$LD_LIBRARY_PATH; "
for so_p in sorted(lib_dir.glob("*.so")):
    re_d = run_sh(f"readelf -d {str(so_p)!r}", t=20).stdout
    rpaths = [l.strip() for l in re_d.splitlines() if "RPATH" in l or "RUNPATH" in l]
    ldd_r = run_sh(ld_env + f"ldd {str(so_p)!r}", t=20).stdout
    missing = [l.strip() for l in ldd_r.splitlines() if "not found" in l]
    nm_r = run_sh(f"nm -D --defined-only {str(so_p)!r}", t=20).stdout
    sb = so_p.read_bytes()
    markers = {m: (m.encode() in sb) for m in ("IBV_DRIVERS", "libhrn5", "Host NDR", "ibv_reg_mr", "TileXRClockSessionCreateV2", "TileXRModelUpdateGlobal")}
    probes = [s for s in ("TileXRProbePublishGlobal", "TileXRProbeSetEnabled", "TileXRProbeIsEnabled", "TileXRProbeVisitGroups", "TileXRProbeRetire") if s in nm_r]
    hdr_r = run_sh(f"readelf -h {str(so_p)!r} | grep Machine", t=10).stdout.strip()
    so_audit[so_p.name] = {
        "size": so_p.stat().st_size,
        "machine": hdr_r,
        "rpaths": rpaths,
        "has_origin": any("$ORIGIN" in x for x in rpaths),
        "has_devlib": any("devlib" in x for x in rpaths),
        "missing": missing,
        "nm_TileXRModelUpdateGlobal": ("TileXRModelUpdateGlobal" in nm_r),
        "probe_symbols": probes,
        "markers": markers,
    }
dl_py = (
    "import ctypes; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "res = {n: ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE') for n in ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so')}; "
    "print('DL=' + str(res))"
)
dl_r = run_sh(ld_env + f"python3 -B -c {dl_py!r}", t=30)
out["wheel"] = {
    "name": whl.name,
    "path": str(whl),
    "size": len(raw),
    "sha256": wsha,
    "entry_count": len(names),
    "entries": names,
    "has_dynamic_control": "tilexr_straggler/dynamic_control.py" in names,
    "has_host_tcp": any("_host_tcp.py" in n for n in names),
    "metadata": meta_txt,
    "so_audit": so_audit,
    "dlopen_rc": dl_r.returncode,
    "dlopen_out": (dl_r.stdout or "").strip()[-300:],
    "dlopen_err": (dl_r.stderr or "").strip()[-300:],
}
print("BBP")
print(json.dumps(out))
print("EBP")
"""

PULL_WHL_PY = """import base64, sys
from pathlib import Path
print("BW_B64")
print(base64.b64encode(Path(sys.argv[1]).read_bytes()).decode("ascii"))
print("EW_B64")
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
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=15",
            "-o", "LogLevel=ERROR",
        ]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        tgz_local = Path(args["green_tgz"])
        p_base = args["peer_base"]
        p_tgz = f"{p_base}/tilexr-src.tar.gz"

        # 1. Stream tarball to peer via ssh stdin
        subprocess.run(p_ssh + [f"mkdir -p {shlex.quote(p_base)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
        with tgz_local.open("rb") as f_in:
            up = subprocess.run(p_ssh + [f"cat > {shlex.quote(p_tgz)}"], stdin=f_in, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up.returncode != 0:
            sys.stdout.write(json.dumps({"aborted": "peer_upload_failed", "rc": up.returncode, "err": _clean(up.stderr.decode("utf-8", "replace"), 300)}) + "\n")
            return 0

        # 2. Build & audit on peer (CPU only)
        cfg_b64 = base64.b64encode(json.dumps({"tgz": p_tgz, "base": p_base, "ref_cache": args["ref_cache"]}).encode("utf-8")).decode("ascii")
        rb = subprocess.run(p_ssh + [f"python3 -B - {cfg_b64}"], input=PEER_BUILD_PY.encode("utf-8"), capture_output=True, timeout=660, creationflags=NO_WIN)
        so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BBP\n" not in so or "EBP" not in so:
            sys.stdout.write(json.dumps({"aborted": "peer_build_parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
            return 0
        res = json.loads(so.split("BBP\n", 1)[1].split("EBP", 1)[0].strip())

        # 3. Pull wheel back to green archive & push to cluster NFS via ssh stdin
        if "wheel" in res:
            out_dir = Path(args["green_out_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(res['wheel']['path'])}"], input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BW_B64\n" in pso and "EW_B64" in pso:
                raw = base64.b64decode(pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", ""))
                got_sha = hashlib.sha256(raw).hexdigest()
                assert got_sha == res["wheel"]["sha256"], "sha mismatch"
                dst = out_dir / res["wheel"]["name"]
                dst.write_bytes(raw)
                res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
                # Upload to cluster NFS
                c_dist = f"{args['remote_ws']}/dist"
                c_whl = f"{c_dist}/{res['wheel']['name']}"
                subprocess.run(c_ssh + [f"mkdir -p {shlex.quote(c_dist)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
                with dst.open("rb") as fw:
                    uc = subprocess.run(c_ssh + [f"cat > {shlex.quote(c_whl)}"], stdin=fw, capture_output=True, timeout=120, creationflags=NO_WIN)
                vsha = subprocess.run(c_ssh + [f"sha256sum {shlex.quote(c_whl)}"], capture_output=True, text=True, timeout=25, creationflags=NO_WIN)
                m = re.search(r"\b([0-9a-f]{64})\b", vsha.stdout or "")
                res["cluster_upload"] = {"path": c_whl, "rc": uc.returncode, "sha256": m.group(1) if m else "", "sha_match": (bool(m) and m.group(1) == got_sha)}
                (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
