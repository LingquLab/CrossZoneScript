#!/usr/bin/env python3
"""v0.2.9 (8f0c84d6) full clean C++14 rebuild, full ELF/strings/symbol audit, archive, and 10/10 Step 2 Linux+Gloo tests."""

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

PEER_BUILD_TEST_PY = r"""import base64, hashlib, json, os, re, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tgz = Path(cfg["tgz"])
base = Path(cfg["base"])
ver = cfg["version"]
drv_view = Path(cfg["drv_view"])
py_exe = cfg["peer_python"]
src = base / "src"
bld = base / "bld"
inst = base / "inst"
dist = base / "dist"
ov = base / "py_overlay"
for d in (src, bld, inst, dist, ov):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

def run_sh(cmd, t=420):
    return subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)

# Check optional verbs.h (cached RPM or extracted dir)
verbs_inc = ""
if Path("/usr/include/infiniband/verbs.h").is_file():
    verbs_inc = "/usr/include"
elif (base / "verbs-sdk/usr/include/infiniband/verbs.h").is_file():
    verbs_inc = str(base / "verbs-sdk/usr/include")

env_prefix = (
    "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
    f"export ASCEND_DRIVER_PATH={str(drv_view)!r}; "
)
gen_args = ["-G", "Ninja"] if shutil.which("ninja") else []
extra_cxx = [f"-DCMAKE_CXX_FLAGS={('-I' + verbs_inc)!r}", f"-DCMAKE_REQUIRED_INCLUDES={verbs_inc!r}"] if verbs_inc else []
ibv_ext = drv_view / "include"
extra_ibv = [f"-DTILEXR_IBV_EXTEND_INCLUDE={str(ibv_ext)!r}"] if (ibv_ext / "ibv_extend.h").is_file() else []

cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src)), "-B", repr(str(bld)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    *extra_cxx,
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
    "ibv_ext": str(ibv_ext) if extra_ibv else "",
    "cfg_rc": rc_cfg.returncode,
    "cfg_lines": [l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines() if any(k in l.lower() for k in ("verbs", "rdma", "soc ", "dav-", "error"))][:12],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1000:]
    print("B029"); print(json.dumps(out)); print("E029"); sys.exit(0)

gen_cache = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
out["have_ibverbs_header"] = ("TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in gen_cache)

rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel 32", t=420)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1200:]
    print("B029"); print(json.dumps(out)); print("E029"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-600:]
    print("B029"); print(json.dumps(out)); print("E029"); sys.exit(0)

rc_whl = run_sh(env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version {ver}", t=120)
out["whl_rc"] = rc_whl.returncode
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    out["whl_tail"] = ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-500:]
    print("B029"); print(json.dumps(out)); print("E029"); sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
unp = base / "unp"
if unp.exists():
    shutil.rmtree(unp)
with zipfile.ZipFile(whl, "r") as zf:
    names = sorted(zf.namelist())
    zf.extractall(unp)
    meta_name = next(n for n in names if n.endswith(".dist-info/METADATA"))
    meta_txt = zf.read(meta_name).decode("utf-8", "replace")

req_syms = (
    "TileXRProbePublishGlobal",
    "TileXRProbeSetEnabled",
    "TileXRProbeIsEnabled",
    "TileXRProbeVisitGroups",
    "TileXRProbeRetire",
    "TileXRProbeStartStep",
    "TileXRProbeRotate",
)
lib_dir = unp / "tilexr_straggler" / "lib"
so_audit = {}
ld_env = env_prefix + f"export LD_LIBRARY_PATH={str(lib_dir)!r}:$LD_LIBRARY_PATH; "
for so_p in sorted(lib_dir.glob("*.so")):
    re_d = run_sh(f"readelf -d {str(so_p)!r}", t=20).stdout
    rpaths = [l.strip() for l in re_d.splitlines() if "RPATH" in l or "RUNPATH" in l]
    ldd_r = run_sh(ld_env + f"ldd {str(so_p)!r}", t=20).stdout
    missing = [l.strip() for l in ldd_r.splitlines() if "not found" in l]
    nm_r = run_sh(f"nm -D --defined-only {str(so_p)!r}", t=20).stdout
    hdr_r = run_sh(f"readelf -h {str(so_p)!r} | grep Machine", t=10).stdout.strip()
    probes = [s for s in req_syms if s in nm_r]
    info = {
        "size": so_p.stat().st_size,
        "machine": hdr_r,
        "rpaths": rpaths,
        "has_origin": any("$ORIGIN" in x for x in rpaths),
        "has_devlib": any("devlib" in x for x in rpaths),
        "missing": missing,
        "nm_TileXRModelUpdateGlobal": ("TileXRModelUpdateGlobal" in nm_r),
        "probe_symbols_n": len(probes),
        "probe_symbols_all7": (len(probes) == 7),
        "has_legacy_TileXRProbePublish": bool(re.search(r"\bTileXRProbePublish\b", nm_r)),
    }
    if so_p.name == "libtilexr_hccl_probe.so":
        st_out = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_EVERY"] = ("TILEXR_HCCL_PROBE_EVERY" in st_out)
        info["has_str_FORMAT"] = ("TILEXR_HCCL_PROBE_FORMAT" in st_out)
    so_audit[so_p.name] = info

dl_py = (
    "import ctypes; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "res = {n: ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE') for n in ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so')}; "
    "print('DL=' + str(res))"
)
dl_r = run_sh(ld_env + f"{py_exe!r} -B -c {dl_py!r}", t=30)

out["wheel"] = {
    "name": whl.name,
    "path": str(whl),
    "size": len(raw),
    "sha256": wsha,
    "entry_count": len(names),
    "has_host_tcp": any("_host_tcp.py" in n for n in names),
    "metadata_version": next((ln.split(":", 1)[1].strip() for ln in meta_txt.splitlines() if ln.startswith("Version:")), ""),
    "so_audit": so_audit,
    "dlopen_rc": dl_r.returncode,
    "dlopen_out": (dl_r.stdout or "").strip()[-260:],
}

# Step 2: isolated --target install + all 10 Linux/Gloo suites
pip_r = run_sh(f"{py_exe!r} -m pip install --no-deps --upgrade --target {str(ov)!r} {str(whl)!r}", t=90)
out["pip_rc"] = pip_r.returncode
bin_dir = ov / "bin"
bin_dir.mkdir(exist_ok=True)
cli_exe = bin_dir / "tilexr-straggler"
cli_exe.write_text(f"#!{py_exe}\nimport sys\nfrom tilexr_straggler.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
cli_exe.chmod(0o755)

env_p = dict(os.environ)
env_p["PATH"] = f"{bin_dir}:{os.path.dirname(py_exe)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{ov}:{src}:{src/'tools/straggler'}:" + env_p.get("PYTHONPATH", "")
env_p["LD_LIBRARY_PATH"] = f"{ov/'tilexr_straggler/lib'}:" + env_p.get("LD_LIBRARY_PATH", "")
env_p["PYTHONUNBUFFERED"] = "1"

runner_snip = (
    "import importlib, sys, traceback, types, unittest\n"
    "src, mod, sub, ov = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]\n"
    "for p in (src + '/tests/diagnostics/' + sub, src + '/tests/diagnostics', src + '/tools/straggler', src, ov):\n"
    "    if p not in sys.path: sys.path.insert(0, p)\n"
    "for k in list(sys.modules):\n"
    "    if k == 'tests' or k.startswith('tests.'): del sys.modules[k]\n"
    "_t = types.ModuleType('tests'); _t.__path__ = [src + '/tests']; sys.modules['tests'] = _t\n"
    "_d = types.ModuleType('tests.diagnostics'); _d.__path__ = [src + '/tests/diagnostics']; sys.modules['tests.diagnostics'] = _d; _t.diagnostics = _d\n"
    "_s = types.ModuleType('tests.diagnostics.' + sub); _s.__path__ = [src + '/tests/diagnostics/' + sub]; sys.modules['tests.diagnostics.' + sub] = _s; setattr(_d, sub, _s)\n"
    "try: m = importlib.import_module(mod)\n"
    "except Exception: traceback.print_exc(); raise SystemExit(2)\n"
    "res = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(m))\n"
    "raise SystemExit(0 if res.wasSuccessful() else 1)\n"
)

ut_mods = [
    ("tests.diagnostics.integration.test_compact_v3", "integration"),
    ("tests.diagnostics.integration.test_training_session", "integration"),
    ("tests.diagnostics.integration.test_phase2a_dynamic", "integration"),
    ("tests.diagnostics.integration.test_hierarchical_clock", "integration"),
    ("tests.diagnostics.integration.test_pangu_probe_step", "integration"),
    ("tests.diagnostics.unit.test_clock_residual", "unit"),
]
test_res = {}
for mod, sub in ut_mods:
    tn = mod.split(".")[-1]
    r = subprocess.run([py_exe, "-B", "-c", runner_snip, str(src), mod, sub, str(ov)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=240)
    comb = ((r.stdout or "") + "\n" + (r.stderr or "")).replace("\r", "")
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED ("))
    skips = [l.strip()[:120] for l in comb.splitlines() if " ... skipped " in l]
    test_res[tn] = {"rc": r.returncode, "summary": ran[:180], "skips": skips[:4], "tail": [l.strip()[:140] for l in comb.splitlines() if l.strip()][-6:] if r.returncode != 0 else []}

# Direct -v run for test_probe_segments.py (so mp.spawn pickles cleanly!)
rp = subprocess.run([py_exe, "-B", "tests/diagnostics/integration/test_probe_segments.py", "-v"], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
pcomb = ((rp.stdout or "") + "\n" + (rp.stderr or "")).replace("\r", "")
test_res["test_probe_segments"] = {
    "rc": rp.returncode,
    "lines": [l.strip() for l in pcomb.splitlines() if " ... " in l or l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED (")],
    "tail": [l.strip()[:140] for l in pcomb.splitlines() if l.strip()][-6:] if rp.returncode != 0 else [],
}

# Direct CLI scripts with tilexr-straggler arg
for script_name in ("test_hccl_probe_analysis.py", "test_perfetto_export.py", "test_timestamp_analysis.py"):
    sp = src / "tests/diagnostics/integration" / script_name
    if sp.is_file():
        rs = subprocess.run([py_exe, "-B", str(sp), str(cli_exe)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
        scomb = ((rs.stdout or "") + "\n" + (rs.stderr or "")).replace("\r", "")
        test_res[script_name.replace(".py", "")] = {
            "rc": rs.returncode,
            "summary": " | ".join(l.strip()[:80] for l in scomb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "PASS") or "passed" in l.lower())[:140],
            "tail": [l.strip()[:140] for l in scomb.splitlines() if l.strip()][-6:] if rs.returncode != 0 else [],
        }

out["step2"] = test_res
print("B029")
print(json.dumps(out))
print("E029")
"""

PULL_WHL_PY = """import base64, sys
from pathlib import Path
print("BW_B64")
print(base64.b64encode(Path(sys.argv[1]).read_bytes()).decode("ascii"))
print("EW_B64")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
            "-o", "LogLevel=ERROR",
        ]
        p_ssh = [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}"]
        out_dir = Path(args["green_out_dir"])
        tgz_local = out_dir / "tilexr-src.tar.gz"
        p_base = args["peer_base"]
        p_tgz = f"{p_base}/tilexr-src.tar.gz"
        subprocess.run(p_ssh + [f"mkdir -p {shlex.quote(p_base)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
        with tgz_local.open("rb") as f_in:
            up = subprocess.run(p_ssh + [f"cat > {shlex.quote(p_tgz)}"], stdin=f_in, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up.returncode != 0:
            sys.stdout.write(json.dumps({"aborted": "upload_failed"}) + "\n")
            return 0
        cfg_b64 = base64.b64encode(json.dumps({
            "tgz": p_tgz,
            "base": p_base,
            "drv_view": args["drv_view"],
            "peer_python": args["peer_python"],
            "version": args["version"],
        }).encode("utf-8")).decode("ascii")
        rb = subprocess.run(p_ssh + [f"python3 -B - {cfg_b64}"], input=PEER_BUILD_TEST_PY.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN)
        so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
        if "B029\n" not in so or "E029" not in so:
            sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
            return 0
        res = json.loads(so.split("B029\n", 1)[1].split("E029", 1)[0].strip())

        if "wheel" in res:
            rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(res['wheel']['path'])}"], input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BW_B64\n" in pso and "EW_B64" in pso:
                raw = base64.b64decode(pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", ""))
                got_sha = hashlib.sha256(raw).hexdigest()
                assert got_sha == res["wheel"]["sha256"]
                dst = out_dir / res["wheel"]["name"]
                dst.write_bytes(raw)
                res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
                (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
