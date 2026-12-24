#!/usr/bin/env python3
"""Generic silent script: build C++14 Release + wheel 0.2.7 on remote, audit ELF/symbols, pull wheel to green."""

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

REMOTE_BUILD_PY = """import base64, hashlib, json, os, re, shutil, subprocess, sys, zipfile
from pathlib import Path

ws = Path(sys.argv[1])
src = ws / "src"
bld = Path(sys.argv[2])
inst = ws / "install"
dist = ws / "dist"
if bld.exists(): shutil.rmtree(bld)
if inst.exists(): shutil.rmtree(inst)
if dist.exists(): shutil.rmtree(dist)
bld.mkdir(parents=True, exist_ok=True)
inst.mkdir(parents=True, exist_ok=True)
dist.mkdir(parents=True, exist_ok=True)

# Detect build deps & CANN env
def run_sh(cmd, t=300):
    return subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)

# Check offline picojson/spdlog/third_party locations
tp = sorted(str(p.relative_to(src)) for p in (src / "third_party").iterdir()) if (src / "third_party").is_dir() else []
cm_txt = (src / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
# Also check if cmake hints live in README or build scripts
hints = []
for f in list(src.glob("CMake*.txt")) + list((src / "cmake").glob("*.cmake")) + list((src / "scripts").glob("*")):
    if f.is_file() and f.stat().st_size < 200000:
        ft = f.read_text(encoding="utf-8", errors="replace")
        for l in ft.splitlines():
            if any(k in l for k in ("TILEXR_BUILD_DIAGNOSTICS", "FETCHCONTENT", "spdlog", "picojson", "SPDLOG", "PICOJSON", "bisheng", "ASCEND_HOME", "infiniband/verbs.h", "LIBIBVERBS")):
                hints.append(f"{f.name}: {l.strip()[:120]}")

# Run CMake configure + build + install + wheel
env_prefix = "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
gen_args = ["-G", "Ninja"] if shutil.which("ninja") else []
cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", shlex_quote if False else repr(str(src)), "-B", repr(str(bld)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    "-DTILEXR_BUILD_DIAGNOSTICS=ON",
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
# Also inspect build_straggler_wheel.py CLI options
bsw_help = run_sh(env_prefix + f"python3 {str(src / 'scripts/build_straggler_wheel.py')!r} --help", t=20)
rc_cfg = run_sh(cfg_cmd, t=180)
out = {
    "third_party": tp,
    "bsw_help": (bsw_help.stdout or "")[:800],
    "cfg_rc": rc_cfg.returncode,
    "cfg_tail": ((rc_cfg.stdout or "") + "\\n" + (rc_cfg.stderr or ""))[-1500:],
}
if rc_cfg.returncode != 0:
    out["hints"] = hints[:25]
    print("BB1"); print(json.dumps(out)); print("EB1")
    sys.exit(0)

bld_cmd = env_prefix + f"cmake --build {str(bld)!r} --parallel 64"
rc_bld = run_sh(bld_cmd, t=420)
out["bld_rc"] = rc_bld.returncode
out["bld_tail"] = ((rc_bld.stdout or "") + "\\n" + (rc_bld.stderr or ""))[-1500:]
if rc_bld.returncode != 0:
    print("BB1"); print(json.dumps(out)); print("EB1")
    sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
out["ins_tail"] = ((rc_ins.stdout or "") + "\\n" + (rc_ins.stderr or ""))[-800:]
if rc_ins.returncode != 0:
    print("BB1"); print(json.dumps(out)); print("EB1")
    sys.exit(0)

whl_cmd = env_prefix + f"python3 {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version 0.2.7"
rc_whl = run_sh(whl_cmd, t=120)
out["whl_rc"] = rc_whl.returncode
out["whl_tail"] = ((rc_whl.stdout or "") + "\\n" + (rc_whl.stderr or ""))[-800:]
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    print("BB1"); print(json.dumps(out)); print("EB1")
    sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
# Static & ELF audit inside unpacked temp dir
unp = bld / "unp_whl"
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
    has_update = "TileXRModelUpdateGlobal" in nm_r
    probes = [s for s in ("TileXRProbePublishGlobal", "TileXRProbeSetEnabled", "TileXRProbeIsEnabled", "TileXRProbeVisitGroups", "TileXRProbeRetire") if s in nm_r]
    hdr_r = run_sh(f"readelf -h {str(so_p)!r} | grep Machine", t=10).stdout.strip()
    so_audit[so_p.name] = {
        "size": so_p.stat().st_size,
        "machine": hdr_r,
        "rpaths": rpaths,
        "has_origin": any("$ORIGIN" in x for x in rpaths),
        "has_devlib": any("devlib" in x for x in rpaths),
        "missing": missing,
        "has_TileXRModelUpdateGlobal": has_update,
        "probe_symbols": probes,
    }
# RTLD_GLOBAL dlopen check
dl_py = (
    "import ctypes, os, sys; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "res = {}; "
    "[res.__setitem__(n, ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE')) for n in ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so')]; "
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
print("BB1")
print(json.dumps(out))
print("EB1")
"""

PULL_WHL_PY = """import base64, sys
from pathlib import Path
raw = Path(sys.argv[1]).read_bytes()
print("BW_B64")
print(base64.b64encode(raw).decode("ascii"))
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
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}",
        ]
        ws = args["remote_ws"]
        bld = args["remote_bld"]
        rb = subprocess.run(
            [ssh_bin] + opts + [f"python3 -B - {shlex.quote(ws)} {shlex.quote(bld)}"],
            input=REMOTE_BUILD_PY.encode("utf-8"), capture_output=True, timeout=660, creationflags=NO_WIN,
        )
        so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BB1\n" not in so or "EB1" not in so:
            sys.stdout.write(json.dumps({"aborted": "build_parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 500), "tail": _clean(so[-500:], 500)}) + "\n")
            return 0
        res = json.loads(so.split("BB1\n", 1)[1].split("EB1", 1)[0].strip())

        # If wheel succeeded, pull back directly via green ssh.EXE (never via Bridge!) & save audit
        if "wheel" in res:
            out_dir = Path(args["green_out_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            rp = subprocess.run(
                [ssh_bin] + opts + [f"python3 -B - {shlex.quote(res['wheel']['path'])}"],
                input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN,
            )
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BW_B64\n" in pso and "EW_B64" in pso:
                b64 = pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", "")
                raw = base64.b64decode(b64)
                got_sha = hashlib.sha256(raw).hexdigest()
                dst = out_dir / res["wheel"]["name"]
                assert got_sha == res["wheel"]["sha256"], "pulled wheel sha mismatch"
                dst.write_bytes(raw)
                res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
                (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
            else:
                res["green_archive_err"] = {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 250)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
