#!/usr/bin/env python3
"""Stage HCE3 rdma-core-devel RPMs to SFS deps/verbs-sdk, full IBVERBS=1 C++14 rebuild of v0.2.9 (8f0c84d6), audit, archive, and Step 2."""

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

REMOTE_PY = r"""import base64, hashlib, json, os, re, shlex, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
base = Path(cfg["tmp_base"])
tgz = Path(cfg["tmp_tgz"])
expected_src_sha = cfg["expected_src_sha"]
sfs_verbs = Path(cfg["sfs_verbs"])
sfs_drv = Path(cfg["sfs_drv"])
sfs_dists = Path(cfg["sfs_dists"])
sfs_bld_arch = Path(cfg["sfs_bld_arch"])
py_exe = cfg["python_bin"]
ver = cfg["version"]

# Verify source archive sha256
got_src_sha = hashlib.sha256(tgz.read_bytes()).hexdigest()
assert got_src_sha == expected_src_sha, (got_src_sha, expected_src_sha)

# 1. Extract uploaded rdma RPMs into persisted SFS deps/verbs-sdk and chown 1000:100
sfs_rpms = sfs_verbs / "rpms"
rpms = sorted(sfs_rpms.glob("*.rpm"))
ext_res = {}
for rp in rpms:
    er = subprocess.run(["bash", "-c", f"cd {shlex.quote(str(sfs_verbs))} && rpm2cpio {shlex.quote(str(rp))} | cpio -idmu 2>/dev/null"], capture_output=True, text=True, timeout=30)
    ext_res[rp.name] = er.returncode
subprocess.run(["chown", "-R", "1000:100", str(sfs_verbs)], capture_output=True, timeout=30)

verbs_inc = sfs_verbs / "usr/include"
ib_dir = verbs_inc / "infiniband"
if not (ib_dir / "verbs.h").is_file():
    print("BIBV"); print(json.dumps({"aborted": "verbs_h_missing_after_extract", "ext_res": ext_res, "rpms": [p.name for p in rpms]})); print("EIBV"); sys.exit(0)

# 2. Prepare clean local build dirs & driver shim (root job has readable /usr/local/Ascend/driver/kernel/inc)
src = base / "src"
bld = base / "bld"
inst = base / "inst"
dist = base / "dist"
ov = base / "py_overlay"
unp = base / "unp"
shim = base / "driver_shim"
for d in (src, bld, inst, dist, ov, unp, shim):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

# Use persisted ibv_extend.h and host-readable driver libs/kernel inc
(shim / "include").mkdir(parents=True, exist_ok=True)
os.symlink(str(sfs_drv / "include/ibv_extend.h"), str(shim / "include/ibv_extend.h"))
os.symlink("/usr/local/Ascend/driver/lib64", str(shim / "lib64"))
(shim / "kernel").mkdir(parents=True, exist_ok=True)
if os.access("/usr/local/Ascend/driver/kernel/inc", os.R_OK):
    os.symlink("/usr/local/Ascend/driver/kernel/inc", str(shim / "kernel/inc"))
elif Path("/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver").is_dir():
    os.symlink("/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver", str(shim / "kernel/inc"))

def run_sh(cmd, t=420):
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=t)

env_prefix = (
    "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
    f"export ASCEND_DRIVER_PATH={str(shim)!r}; "
)
ibv_ext_dir = str(sfs_drv / "include")
cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src)), "-B", repr(str(bld)),
    "-G", "Ninja",
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    f"-DCMAKE_CXX_FLAGS={('-I' + str(verbs_inc))!r}",
    f"-DCMAKE_REQUIRED_INCLUDES={str(verbs_inc)!r}",
    f"-DTILEXR_IBV_EXTEND_INCLUDE={ibv_ext_dir!r}",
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
    "ext_res": ext_res,
    "ib_header_count": len(os.listdir(ib_dir)),
    "verbs_h_persisted": str(ib_dir / "verbs.h"),
    "cfg_rc": rc_cfg.returncode,
    "cfg_lines": [l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines() if any(k in l.lower() for k in ("verbs", "ibv", "rdma", "dav-", "soc ", "error"))][:14],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1000:]
    print("BIBV"); print(json.dumps(out)); print("EIBV"); sys.exit(0)

cache_txt = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
out["cache_ibv_lines"] = [l.strip() for l in cache_txt.splitlines() if "TILEXR_HAVE_IBV" in l or "TILEXR_BUILD_RDMA:" in l or "TILEXR_IBV_EXTEND_INCLUDE:" in l]
out["have_ibverbs_header"] = ("TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in cache_txt)
if not out["have_ibverbs_header"]:
    out["aborted"] = "ibverbs_header_not_1"
    print("BIBV"); print(json.dumps(out)); print("EIBV"); sys.exit(0)

rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel 64", t=420)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1200:]
    print("BIBV"); print(json.dumps(out)); print("EIBV"); sys.exit(0)

# Capture compile flags confirmation for tile-comm
flags_p = bld / "src/comm/CMakeFiles/tile-comm.dir/flags.make"
if flags_p.is_file():
    ft = flags_p.read_text(encoding="utf-8", errors="replace")
    out["tile_comm_have_ibverbs_def"] = ("-DTILEXR_HAVE_IBVERBS=1" in ft)
    out["tile_comm_have_ibv_extend_def"] = ("-DTILEXR_HAVE_IBV_EXTEND=1" in ft)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-600:]
    print("BIBV"); print(json.dumps(out)); print("EIBV"); sys.exit(0)

rc_whl = run_sh(env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version {ver}", t=120)
out["whl_rc"] = rc_whl.returncode
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    out["whl_tail"] = ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-500:]
    print("BIBV"); print(json.dumps(out)); print("EIBV"); sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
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
    hdr_r = run_sh(f"readelf -h {str(so_p)!r} | grep Machine", t=10).stdout.strip().splitlines()[-1].strip()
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
    if so_p.name == "libtile-comm.so":
        st_tc = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_rdma_ndr"] = ("rdma_ndr" in st_tc)
        info["has_str_RDMA_selected"] = ("RDMA selected" in st_tc)
        info["has_str_Auto_discovered_RDMA"] = ("Auto-discovered RDMA NIC" in st_tc)
    if so_p.name == "libtilexr_hccl_probe.so":
        st_pr = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_EVERY"] = ("TILEXR_HCCL_PROBE_EVERY" in st_pr)
        info["has_str_FORMAT"] = ("TILEXR_HCCL_PROBE_FORMAT" in st_pr)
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
    "dlopen_out": next((l for l in (dl_r.stdout or "").splitlines() if l.startswith("DL=")), ""),
}

# 3. Persist wheel + sha256 to SFS dists/ and CMakeCache.txt + audit.json to builds/0.2.9-8f0c84d6/ with chown 1000:100
sfs_dists.mkdir(parents=True, exist_ok=True)
sfs_bld_arch.mkdir(parents=True, exist_ok=True)
tmp_whl = sfs_dists / (whl.name + ".tmp")
shutil.copy2(whl, tmp_whl)
os.replace(tmp_whl, sfs_dists / whl.name)
(sfs_dists / (whl.name + ".sha256")).write_text(f"{wsha}  {whl.name}\n", encoding="utf-8")
shutil.copy2(bld / "CMakeCache.txt", sfs_bld_arch / "CMakeCache.txt")
(sfs_bld_arch / "audit.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
subprocess.run(["chown", "-R", "1000:100", str(sfs_dists), str(sfs_bld_arch)], capture_output=True, timeout=30)
out["sfs_wheel"] = str(sfs_dists / whl.name)

# 4. Step 2 fast regression on NEW IBVERBS=1 wheel inside isolated --target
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
step2 = {}
for mod, sub in (("tests.diagnostics.integration.test_compact_v3", "integration"), ("tests.diagnostics.integration.test_phase2a_dynamic", "integration")):
    tn = mod.split(".")[-1]
    r = subprocess.run([py_exe, "-B", "-c", runner_snip, str(src), mod, sub, str(ov)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
    comb = ((r.stdout or "") + "\n" + (r.stderr or "")).replace("\r", "")
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED ("))
    skips = [l.strip()[:120] for l in comb.splitlines() if " ... skipped " in l]
    step2[tn] = {"rc": r.returncode, "summary": ran[:160], "skips": skips}

rp = subprocess.run([py_exe, "-B", "tests/diagnostics/integration/test_probe_segments.py", "-v"], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
pcomb = ((rp.stdout or "") + "\n" + (rp.stderr or "")).replace("\r", "")
step2["test_probe_segments"] = {
    "rc": rp.returncode,
    "lines": [l.strip() for l in pcomb.splitlines() if " ... " in l or l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED (")],
    "tail": [l.strip()[:140] for l in pcomb.splitlines() if l.strip()][-6:] if rp.returncode != 0 else [],
}
out["step2"] = step2

# Grab exact v0.2.9 training_session & Segments API signatures for Step 3 Case N2 wrapper
sg_txt = (unp / "tilexr_straggler/segments.py").read_text(encoding="utf-8", errors="replace")
tr_txt = (unp / "tilexr_straggler/training.py").read_text(encoding="utf-8", errors="replace")
dc_txt = (unp / "tilexr_straggler/dynamic_control.py").read_text(encoding="utf-8", errors="replace")
out["v029_api"] = {
    "tr_sig": tr_txt[tr_txt.find("def training_session("):tr_txt.find("def training_session(") + 460] if "def training_session(" in tr_txt else "",
    "sg_init": sg_txt[sg_txt.find("def __init__("):sg_txt.find("def __init__(") + 320] if "def __init__(" in sg_txt else "",
    "sg_has_auto_recal": "auto_recalibrate_interval_s" in sg_txt,
    "sg_has_prepare": "prepare_segment" in sg_txt,
    "sg_has_allow_control": "allow_control" in sg_txt,
    "dc_has_set_sampling": "set_sampling" in dc_txt,
}

print("BIBV")
print(json.dumps(out))
print("EIBV")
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
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
        "-o", "LogLevel=ERROR",
    ]
    c_ssh = [ssh_bin, *opts, f"root@{args['entry_host']}"]

    # Create remote staging dirs
    tmp_base = args["tmp_base"]
    sfs_verbs = args["sfs_verbs"]
    sfs_rpms = f"{sfs_verbs}/rpms"
    subprocess.run(c_ssh + [f"mkdir -p {shlex.quote(tmp_base)} {shlex.quote(sfs_rpms)}"], capture_output=True, timeout=25, creationflags=NO_WIN)

    # Stream RPMs from green to persisted SFS deps/verbs-sdk/rpms
    rpm_dir = Path(args["green_rpm_dir"])
    rpm_files = sorted(rpm_dir.glob("*.rpm"))
    if not rpm_files:
        sys.stdout.write(json.dumps({"aborted": "green_rpms_missing", "rpm_dir": str(rpm_dir)}) + "\n")
        return 0
    for rp in rpm_files:
        with rp.open("rb") as fr:
            up = subprocess.run(c_ssh + [f"cat > {shlex.quote(sfs_rpms + '/' + rp.name)}"], stdin=fr, capture_output=True, timeout=120, creationflags=NO_WIN)
            if up.returncode != 0:
                sys.stdout.write(json.dumps({"aborted": "rpm_upload_failed", "rpm": rp.name, "rc": up.returncode}) + "\n")
                return 0

    # Stream source tarball to /tmp
    out_dir = Path(args["green_out_dir"])
    tgz_local = out_dir / "tilexr-src.tar.gz"
    tmp_tgz = f"{tmp_base}/tilexr-src.tar.gz"
    with tgz_local.open("rb") as ft:
        up2 = subprocess.run(c_ssh + [f"cat > {shlex.quote(tmp_tgz)}"], stdin=ft, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up2.returncode != 0:
            sys.stdout.write(json.dumps({"aborted": "src_upload_failed"}) + "\n")
            return 0

    cfg_b64 = base64.b64encode(json.dumps({
        "tmp_base": tmp_base,
        "tmp_tgz": tmp_tgz,
        "expected_src_sha": args["expected_src_sha"],
        "sfs_verbs": sfs_verbs,
        "sfs_drv": args["sfs_drv"],
        "sfs_dists": args["sfs_dists"],
        "sfs_bld_arch": args["sfs_bld_arch"],
        "python_bin": args["python_bin"],
        "version": args["version"],
    }).encode("utf-8")).decode("ascii")
    rb = subprocess.run(c_ssh + [f"{args['python_bin']} -B - {cfg_b64}"], input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN)
    so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BIBV\n" not in so or "EIBV" not in so:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    res = json.loads(so.split("BIBV\n", 1)[1].split("EIBV", 1)[0].strip())

    # Pull official IBVERBS=1 wheel back to green archive (backing up prior non-RDMA wheel/audit)
    if "wheel" in res and res.get("have_ibverbs_header"):
        rp = subprocess.run(c_ssh + [f"{args['python_bin']} -B - {shlex.quote(res['wheel']['path'])}"], input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BW_B64\n" in pso and "EW_B64" in pso:
            raw = base64.b64decode(pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", ""))
            got_sha = hashlib.sha256(raw).hexdigest()
            assert got_sha == res["wheel"]["sha256"]
            dst = out_dir / res["wheel"]["name"]
            if dst.is_file():
                bak = out_dir / (dst.name + ".no-ibverbs.bak")
                if not bak.exists():
                    dst.rename(bak)
            old_aud = out_dir / "audit.json"
            if old_aud.is_file():
                bak_a = out_dir / "audit.no-ibverbs.json"
                if not bak_a.exists():
                    old_aud.rename(bak_a)
            dst.write_bytes(raw)
            (out_dir / (dst.name + ".sha256")).write_text(f"{got_sha}  {dst.name}\n", encoding="utf-8")
            (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
            res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
