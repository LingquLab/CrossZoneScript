#!/usr/bin/env python3
"""Upstream 5-PR verification Step 1+2: OBS process cleanup, isolated green merge, aarch64 IBVERBS=1 build/audit, C++14 & rdma tests, wheel 0.1.0, real Gloo integration tests, and 950DT port probe."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PY = r"""import base64, ctypes, hashlib, json, os, re, shutil, signal, subprocess, sys, tarfile, time, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
os.environ["ASCEND_VISIBLE_DEVICES"] = ""
os.environ["CUDA_VISIBLE_DEVICES"] = ""

def _ancestors():
    anc = {os.getpid()}
    cur = os.getpid()
    for _ in range(32):
        try:
            st = open(f"/proc/{cur}/stat", "r", encoding="utf-8", errors="replace").read()
            ppid = int(st.rsplit(")", 1)[1].split()[1])
        except Exception:
            break
        if ppid <= 1 or ppid in anc:
            break
        anc.add(ppid)
        cur = ppid
    return anc

def _cleanup_obs_scans(needle):
    if not needle:
        return {"skipped": True}
    anc = _ancestors()
    my_uid = os.getuid()
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in anc:
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != my_uid:
                continue
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
        except Exception:
            continue
        if needle in cmd and "python" in cmd.lower():
            found.append((pid, cmd[:200]))
    killed = []
    for pid, cmd in found:
        rec = {"pid": pid, "cmd": cmd, "term": False, "kill": False}
        try:
            os.kill(pid, signal.SIGTERM)
            rec["term"] = True
        except ProcessLookupError:
            pass
        killed.append(rec)
    if killed:
        time.sleep(1.0)
        for rec in killed:
            try:
                os.kill(rec["pid"], 0)
                os.kill(rec["pid"], signal.SIGKILL)
                rec["kill"] = True
            except ProcessLookupError:
                pass
    rem = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in anc:
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != my_uid:
                continue
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
        except Exception:
            continue
        if needle in cmd and "python" in cmd.lower():
            rem.append(pid)
    return {"found": len(found), "killed": killed, "remaining": rem}

out = {
    "uid": os.getuid(),
    "host": os.uname().nodename,
    "obs_cleanup": _cleanup_obs_scans(cfg.get("obs_needle", "")),
}

base = Path(cfg["tmp_base"])
tgz = Path(cfg["tmp_tgz"])
expected_src_sha = cfg["expected_src_sha"]
sfs_verbs = Path(cfg["sfs_verbs"])
sfs_drv = Path(cfg["sfs_drv"])
py_exe = cfg["python_bin"]
ver = cfg["version"]

if hashlib.sha256(tgz.read_bytes()).hexdigest() != expected_src_sha:
    out["aborted"] = "src_sha_mismatch"
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

verbs_inc = sfs_verbs / "usr/include"
ibv_ext_dir = sfs_drv / "include"
if not (verbs_inc / "infiniband/verbs.h").is_file():
    out["aborted"] = "verbs_h_missing"
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)
if not (ibv_ext_dir / "ibv_extend.h").is_file():
    out["aborted"] = "ibv_extend_h_missing"
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

src, bld, bld_rdma, inst, dist, ov, unp = [base / n for n in ("src", "bld", "bld_rdma", "inst", "dist", "py_overlay", "unp")]
for d in (src, bld, bld_rdma, inst, dist, ov, unp):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

def run_sh(cmd, t=420):
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=t)

def parse_ctest(txt):
    txt = (txt or "").replace("\r", "")
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    summary = next((l for l in reversed(lines) if "tests passed" in l or "tests failed" in l or "Test Passed" in l), "")
    passed = []
    failed = []
    for l in lines:
        m = re.match(r"^\d+/\d+\s+Test\s+#\d+:\s+(\S+)\s+\.+\s+(Passed|.+Failed.*)$", l)
        if m:
            if m.group(2) == "Passed":
                passed.append(m.group(1))
            else:
                failed.append(f"{m.group(1)}:{m.group(2)}")
    return {"summary": summary[:160], "passed_n": len(passed), "passed": passed, "failed": failed}

env_prefix = (
    "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || "
    "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true; "
    f"export ASCEND_DRIVER_PATH={str(sfs_drv)!r}; "
    "export ASCEND_VISIBLE_DEVICES=''; export CUDA_VISIBLE_DEVICES=''; "
)
gen_args = ["-G", "Ninja"] if shutil.which("ninja") else []
ncpu = max(8, min(32, os.cpu_count() or 16))

# 1) Main CMake configure/build/install (pure passive 4 .so, TILEXR_BUILD_TESTS=ON)
cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src)), "-B", repr(str(bld)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_CXX_STANDARD=14",
    f"-DCMAKE_CXX_FLAGS={('-I' + str(verbs_inc))!r}",
    f"-DCMAKE_REQUIRED_INCLUDES={str(verbs_inc)!r}",
    f"-DTILEXR_IBV_EXTEND_INCLUDE={str(ibv_ext_dir)!r}",
    "-DTILEXR_BUILD_DIAGNOSTICS=ON",
    "-DTILEXR_BUILD_RDMA=ON",
    "-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT",
    "-DTILEXR_BUILD_TESTS=ON",
    "-DTILEXR_BUILD_UNITEST=OFF",
    "-DTILEXR_BUILD_EP=OFF",
    "-DTILEXR_BUILD_COLLECTIVES=OFF",
    "-DTILEXR_BUILD_RELAY=OFF",
    "-DTILEXR_BUILD_ELASTIC_MEMORY=OFF",
    "-DTILEXR_BUILD_MOONEP=OFF",
    "-DTILEXR_BUILD_MOONEP_PLANNER=OFF",
    f"-DCMAKE_INSTALL_PREFIX={str(inst)!r}",
])
rc_cfg = run_sh(cfg_cmd, t=180)
out["cfg_rc"] = rc_cfg.returncode
out["cfg_lines"] = [
    l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines()
    if any(k in l.lower() for k in ("verbs", "ibv", "rdma", "dav-", "soc ", "diagnostics", "error"))
][:20]
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1200:]
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

cache_txt = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
out["cache_lines"] = [
    l.strip() for l in cache_txt.splitlines()
    if any(k in l for k in ("TILEXR_HAVE_IBV", "TILEXR_BUILD_RDMA:", "TILEXR_BUILD_DIAGNOSTICS:", "TILEXR_BUILD_COLLECTIVES:", "TILEXR_BUILD_TESTS:", "TILEXR_DIAGNOSTICS_SOC_TYPE:", "TILEXR_IBV_EXTEND_INCLUDE:"))
]
out["have_ibverbs_header"] = ("TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in cache_txt)
out["have_ibv_extend_header"] = ("TILEXR_HAVE_IBV_EXTEND_HEADER:INTERNAL=1" in cache_txt)
out["rdma_on"] = ("TILEXR_BUILD_RDMA:BOOL=ON" in cache_txt)
out["diagnostics_on"] = ("TILEXR_BUILD_DIAGNOSTICS:BOOL=ON" in cache_txt)
out["collectives_off"] = ("TILEXR_BUILD_COLLECTIVES:BOOL=OFF" in cache_txt)
if not (out["have_ibverbs_header"] and out["have_ibv_extend_header"] and out["rdma_on"] and out["diagnostics_on"]):
    out["aborted"] = "cmake_gate_failed"
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel {ncpu}", t=540)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1400:]
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-700:]
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

# 2) Run diagnostics CTest suite (CPU tests; avoid launching any NPU test)
ct_diag_n = run_sh(env_prefix + f"ctest --test-dir {str(bld)!r} -N", t=30)
diag_all_tests = re.findall(r"Test\s+#\d+:\s+(\S+)", ct_diag_n.stdout or "")
diag_rx = "clock_drift_cpu|clock_rdma_queue_cpu|test_tilexr_straggler_header_compile|test_tilexr_diagnostics_kernel_ownership|test_straggler_analysis|test_straggler_session|hccl_probe_compact_v3_cpu|hccl_probe_sampler_drain_rotate_cpu|hccl_probe_abi_cpu|external_timestamp_analysis_cli|sleep_at_rdma_profile_export_cpu|clock_python_api|clock_validation_contract|clock_holdout_statistics"
ct_diag = run_sh(env_prefix + f"ctest --test-dir {str(bld)!r} -R '{diag_rx}' --output-on-failure", t=180)
out["ctest_diag_registered"] = diag_all_tests
out["ctest_diag"] = {"rc": ct_diag.returncode, **parse_ctest((ct_diag.stdout or "") + "\n" + (ct_diag.stderr or ""))}
if ct_diag.returncode != 0:
    out["ctest_diag"]["tail"] = ((ct_diag.stdout or "") + "\n" + (ct_diag.stderr or ""))[-1000:]

# 3) Build & run standalone tests/rdma CTest suite (PR-0)
rdma_cfg_cmd = env_prefix + " ".join([
    "cmake", "-S", repr(str(src / "tests/rdma")), "-B", repr(str(bld_rdma)),
    *gen_args,
    "-DCMAKE_BUILD_TYPE=Release",
    f"-DCMAKE_CXX_FLAGS={('-I' + str(verbs_inc))!r}",
    f"-DCMAKE_REQUIRED_INCLUDES={str(verbs_inc)!r}",
    f"-DTILEXR_IBV_EXTEND_INCLUDE={str(ibv_ext_dir)!r}",
])
rc_rcfg = run_sh(rdma_cfg_cmd, t=120)
rdma_res = {"cfg_rc": rc_rcfg.returncode}
if rc_rcfg.returncode == 0:
    rc_rbld = run_sh(env_prefix + f"cmake --build {str(bld_rdma)!r} --parallel {ncpu}", t=240)
    rdma_res["bld_rc"] = rc_rbld.returncode
    if rc_rbld.returncode == 0:
        ct_rdma = run_sh(env_prefix + f"ctest --test-dir {str(bld_rdma)!r} --output-on-failure", t=180)
        rdma_res["ctest_rc"] = ct_rdma.returncode
        rdma_res.update(parse_ctest((ct_rdma.stdout or "") + "\n" + (ct_rdma.stderr or "")))
        if ct_rdma.returncode != 0:
            rdma_res["tail"] = ((ct_rdma.stdout or "") + "\n" + (ct_rdma.stderr or ""))[-1000:]
    else:
        rdma_res["bld_tail"] = ((rc_rbld.stdout or "") + "\n" + (rc_rbld.stderr or ""))[-900:]
else:
    rdma_res["cfg_tail"] = ((rc_rcfg.stdout or "") + "\n" + (rc_rcfg.stderr or ""))[-900:]
out["ctest_rdma"] = rdma_res

# 4) Build wheel (version 0.1.0, full ELF/symbol audit enabled)
rc_whl = run_sh(env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version {ver}", t=120)
out["whl_rc"] = rc_whl.returncode
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    out["whl_tail"] = ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-700:]
    print("BUP5"); print(json.dumps(out)); print("EUP5"); sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
with zipfile.ZipFile(whl, "r") as zf:
    names = sorted(zf.namelist())
    zf.extractall(unp)
    meta_name = next(n for n in names if n.endswith(".dist-info/METADATA"))
    meta_txt = zf.read(meta_name).decode("utf-8", "replace")

so_entries = [n for n in names if n.endswith(".so")]
o_entries = [n for n in names if n.endswith(".o")]

req_probe_syms = (
    "TileXRProbePublish", "TileXRProbePublishGlobal", "TileXRProbeSetEnabled", "TileXRProbeIsEnabled",
    "TileXRProbeVisitGroups", "TileXRProbeRetire", "TileXRProbeStartStep", "TileXRProbeRotate",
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
    hdr_lines = [l.strip() for l in run_sh(f"readelf -h {str(so_p)!r}", t=10).stdout.splitlines() if "Machine:" in l]
    info = {
        "size": so_p.stat().st_size,
        "sha12": hashlib.sha256(so_p.read_bytes()).hexdigest()[:12],
        "machine": hdr_lines[0] if hdr_lines else "",
        "rpaths": rpaths,
        "has_origin": any("$ORIGIN" in x for x in rpaths),
        "has_devlib": any("devlib" in x for x in rpaths),
        "missing": missing,
    }
    if so_p.name == "libtile-comm.so":
        st_tc = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_RDMA_selected"] = ("RDMA selected" in st_tc)
        info["has_str_Auto_discovered_RDMA"] = ("Auto-discovered RDMA NIC" in st_tc)
    elif so_p.name == "libtilexr-diagnostics.so":
        info["nm_TileXRStragglerCreateDetached"] = ("TileXRStragglerCreateDetached" in nm_r)
        info["nm_TileXRModelUpdateGlobal"] = ("TileXRModelUpdateGlobal" in nm_r)
    elif so_p.name == "libtilexr-clock.so":
        info["clock_syms"] = [s for s in ("TileXRClockSessionResultSize", "TileXRClockSessionCreateV2", "TileXRClockSessionSynchronize", "TileXRClockSessionGetTopology", "TileXRClockSessionDestroy") if s in nm_r]
    elif so_p.name == "libtilexr_hccl_probe.so":
        info["probe_syms_n"] = sum(1 for s in req_probe_syms if s in nm_r)
        info["has_str_EVERY"] = ("TILEXR_HCCL_PROBE_EVERY" in run_sh(f"strings {str(so_p)!r}", t=20).stdout)
    so_audit[so_p.name] = info

dl_py = (
    "import ctypes; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "names = ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so'); "
    "res = {n: ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE') for n in names}; "
    "print('DL=' + str(res))"
)
dl_r = run_sh(ld_env + f"{py_exe!r} -B -c {dl_py!r}", t=30)

out["wheel"] = {
    "name": whl.name, "path": str(whl), "size": len(raw), "sha256": wsha,
    "entry_count": len(names), "so_count": len(so_entries), "o_count": len(o_entries),
    "so_names": [Path(n).name for n in so_entries],
    "o_names": [Path(n).name for n in o_entries],
    "has_tilexr_link": any("libtilexr-link" in n for n in names),
    "has_host_tcp": any("_host_tcp.py" in n for n in names),
    "has_control_plane": any(n.endswith("/control_plane.py") for n in names),
    "metadata_version": next((ln.split(":", 1)[1].strip() for ln in meta_txt.splitlines() if ln.startswith("Version:")), ""),
    "so_audit": so_audit,
    "dlopen_rc": dl_r.returncode,
    "dlopen_out": next((l for l in (dl_r.stdout or "").splitlines() if l.startswith("DL=")), ""),
}
out["cache_path"] = str(bld / "CMakeCache.txt")

# 5) Step 2: isolated --target install + ABI size check + 4 Python integration suites + CLI smoke
pip_r = run_sh(f"{py_exe!r} -m pip install --no-deps --upgrade --target {str(ov)!r} {str(whl)!r}", t=90)
out["pip_rc"] = pip_r.returncode
bin_dir = ov / "bin"
bin_dir.mkdir(exist_ok=True)
cli_exe = bin_dir / "tilexr-straggler"
cli_exe.write_text(f"#!{py_exe}\nimport sys\nfrom tilexr_straggler.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
cli_exe.chmod(0o755)

env_p = dict(os.environ)
env_p["PATH"] = f"{bin_dir}:{os.path.dirname(py_exe)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{ov}:{src}:{src/'tools/straggler'}:{src/'scripts'}:" + env_p.get("PYTHONPATH", "")
env_p["LD_LIBRARY_PATH"] = f"{ov/'tilexr_straggler/lib'}:" + env_p.get("LD_LIBRARY_PATH", "")
env_p["PYTHONUNBUFFERED"] = "1"
env_p["ASCEND_VISIBLE_DEVICES"] = ""
env_p["CUDA_VISIBLE_DEVICES"] = ""

abi_py = '''import ctypes, json, tilexr_straggler
from tilexr_straggler import hierarchy, _libs
lib = ctypes.CDLL(str(_libs.lib_dir() / "libtilexr-clock.so"))
lib.TileXRClockSessionResultSize.argtypes = []
lib.TileXRClockSessionResultSize.restype = ctypes.c_size_t
c_sz = int(lib.TileXRClockSessionResultSize())
py_sz = int(ctypes.sizeof(hierarchy._Sync))
gloo = False
tv = None
try:
    import torch, torch.distributed as dist
    tv = torch.__version__
    gloo = bool(dist.is_gloo_available())
except Exception as e:
    tv = type(e).__name__
print(json.dumps({
    "pkg_file": tilexr_straggler.__file__,
    "c_result_size": c_sz,
    "py_sync_size": py_sz,
    "match_10288": (c_sz == py_sz == 10288),
    "torch_ver": tv,
    "gloo_available": gloo,
}))
'''
r_abi = subprocess.run([py_exe, "-B", "-c", abi_py], cwd=str(base), env=env_p, capture_output=True, text=True, timeout=30)
if r_abi.returncode == 0 and (r_abi.stdout or "").strip().splitlines():
    out["abi_and_torch"] = json.loads(r_abi.stdout.strip().splitlines()[-1])
else:
    out["abi_and_torch"] = {"rc": r_abi.returncode, "err": (r_abi.stderr or "")[-300:]}

# CLI smoke: probe-lib / lib-dir
cli_smoke = {}
for sub in ("probe-lib", "lib-dir"):
    rc = subprocess.run([str(cli_exe), sub], cwd=str(base), env=env_p, capture_output=True, text=True, timeout=20)
    cli_smoke[sub] = {"rc": rc.returncode, "out": (rc.stdout or "").strip()[:200], "err": (rc.stderr or "").strip()[:160]}
out["cli_smoke"] = cli_smoke

# Run the 4 requested Python integration test suites (ensuring overlay stays ahead on sys.path)
ut_runner = (
    "import importlib.util, os, sys, tempfile, unittest\n"
    "path, ov = sys.argv[1], sys.argv[2]\n"
    "if ov in sys.path: sys.path.remove(ov)\n"
    "sys.path.insert(0, ov)\n"
    "glog = os.path.join(tempfile.gettempdir(), f'up5pr_gloo_{os.getpid()}.log')\n"
    "try:\n"
    "    import torch.distributed as _dist\n"
    "    _orig_ipg = _dist.init_process_group\n"
    "    def _wrap_ipg(*a, **kw):\n"
    "        with open(glog, 'a', encoding='utf-8') as _f: _f.write(str(a[0] if a else kw.get('backend', '')) + '\\n')\n"
    "        return _orig_ipg(*a, **kw)\n"
    "    _dist.init_process_group = _wrap_ipg\n"
    "except Exception:\n"
    "    pass\n"
    "spec = importlib.util.spec_from_file_location('tmod', path)\n"
    "m = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(m)\n"
    "if ov in sys.path: sys.path.remove(ov)\n"
    "sys.path.insert(0, ov)\n"
    "import tilexr_straggler; print('USING_PKG=' + tilexr_straggler.__file__)\n"
    "res = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(m))\n"
    "cnt = 0\n"
    "if os.path.exists(glog):\n"
    "    lines = open(glog, encoding='utf-8').read().splitlines()\n"
    "    cnt = sum(1 for x in lines if x == 'gloo')\n"
    "    try: os.remove(glog)\n"
    "    except Exception: pass\n"
    "print(f'GLOO_INIT_COUNT={cnt}')\n"
    "raise SystemExit(0 if res.wasSuccessful() else 1)\n"
)
step2 = {}
for fn in ("test_hierarchical_clock.py", "test_training_segments.py", "test_straggler_cli.py"):
    sp = src / "tests/diagnostics/integration" / fn
    ts = time.monotonic()
    r = subprocess.run([py_exe, "-B", "-c", ut_runner, str(sp), str(ov)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=300)
    dt = round(time.monotonic() - ts, 3)
    comb = ((r.stdout or "") + "\n" + (r.stderr or "")).replace("\r", "")
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED ("))
    skips = [l.strip()[:120] for l in comb.splitlines() if " ... skipped " in l]
    pkg_line = next((l.strip() for l in comb.splitlines() if l.startswith("USING_PKG=")), "")
    gloo_cnt = next((l.strip() for l in comb.splitlines() if l.startswith("GLOO_INIT_COUNT=")), "")
    step2[fn.replace(".py", "")] = {
        "rc": r.returncode, "wall_s": dt, "pkg": pkg_line, "summary": ran[:180],
        "skips": skips, "gloo_init": gloo_cnt,
        "tail": [l.strip()[:140] for l in comb.splitlines() if l.strip()][-8:] if r.returncode != 0 else [],
    }

ts = time.monotonic()
rt = subprocess.run([py_exe, "-B", str(src / "tests/diagnostics/integration/test_timestamp_analysis.py"), str(cli_exe)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
dt = round(time.monotonic() - ts, 3)
tcomb = ((rt.stdout or "") + "\n" + (rt.stderr or "")).replace("\r", "")
step2["test_timestamp_analysis"] = {
    "rc": rt.returncode, "wall_s": dt,
    "summary": "PASS" if rt.returncode == 0 else "FAIL",
    "skips": [l.strip()[:120] for l in tcomb.splitlines() if "skip" in l.lower()],
    "tail": [l.strip()[:140] for l in tcomb.splitlines() if l.strip()][-6:] if rt.returncode != 0 else [],
}
out["step2"] = step2

print("BUP5")
print(json.dumps(out))
print("EUP5")
"""

PULL_FILE_PY = """import base64, sys
from pathlib import Path
print("BF_B64")
print(base64.b64encode(Path(sys.argv[1]).read_bytes()).decode("ascii"))
print("EF_B64")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _pull_file(c_ssh, py_bin, remote_path: str, local_dst: Path) -> tuple[bool, int, str]:
    rp = subprocess.run(c_ssh + [f"{py_bin} -B - {shlex.quote(remote_path)}"], input=PULL_FILE_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
    pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BF_B64\n" not in pso or "EF_B64" not in pso:
        return False, 0, ""
    raw = base64.b64decode(pso.split("BF_B64\n", 1)[1].split("EF_B64", 1)[0].strip().replace("\n", ""))
    local_dst.write_bytes(raw)
    return True, len(raw), hashlib.sha256(raw).hexdigest()


def _cleanup_green_obs(pattern: str) -> dict:
    if not pattern:
        return {"skipped": True}
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*{pattern}*' }} | "
        "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
    raw = (r.stdout or "").strip()
    if not raw:
        return {"found": 0, "stopped": []}
    try:
        items = json.loads(raw)
        if isinstance(items, dict):
            items = [items]
    except Exception:
        return {"parse_err": raw[:160]}
    stopped = []
    for it in items:
        pid = int(it.get("ProcessId", 0))
        if pid and pid != os.getpid():
            subprocess.run(["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {pid} -Force -ErrorAction SilentlyContinue"], capture_output=True, timeout=10, creationflags=NO_WIN)
            stopped.append(pid)
    return {"found": len(items), "stopped": stopped}


def _probe_tcp(host: str, ports: list[int]) -> dict[str, str]:
    res = {}
    for p in ports:
        try:
            with socket.create_connection((host, int(p)), timeout=2.0):
                res[str(p)] = "tcp_open"
        except Exception as exc:
            res[str(p)] = type(exc).__name__
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))

    repo = args["green_repo_dir"]
    green_obs_cleanup = _cleanup_green_obs(args.get("green_obs_pattern", ""))
    wt = Path(args["green_worktree_dir"])
    out_dir = Path(args["green_out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    branches = args["branches"]
    exp = args["expected_shas"]

    # 1) Fetch and verify exact 40-char SHAs
    fr = subprocess.run(["git", "-C", repo, "fetch", "origin", *branches], capture_output=True, text=True, timeout=180, creationflags=NO_WIN)
    if fr.returncode != 0:
        sys.stdout.write(json.dumps({"aborted": "git_fetch_failed", "rc": fr.returncode, "err": _clean(fr.stderr, 260)}) + "\n")
        return 0
    actual = {}
    for k, ref in exp.items():
        r = subprocess.run(["git", "-C", repo, "rev-parse", f"origin/{k}"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN)
        actual[k] = r.stdout.strip()
        if r.returncode != 0 or actual[k] != ref:
            sys.stdout.write(json.dumps({"aborted": "sha_mismatch", "ref": k, "actual": actual[k], "expected": ref}) + "\n")
            return 0

    # Verify PR-2 and PR-3 are ancestors of PR-4
    anc_ok = {}
    for k in ("feat/straggler-hierarchical-clock", "feat/straggler-training-segments"):
        ar = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", exp[k], exp["feat/straggler-offline-cli"]], capture_output=True, text=True, timeout=20, creationflags=NO_WIN)
        anc_ok[k] = (ar.returncode == 0)
    if not all(anc_ok.values()):
        sys.stdout.write(json.dumps({"aborted": "ancestor_check_failed", "anc_ok": anc_ok}) + "\n")
        return 0

    # 2) Isolated temp worktree merge (zero edits to main repo or other worktrees)
    if wt.exists():
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", str(wt)], capture_output=True, timeout=60, creationflags=NO_WIN)
        if wt.exists():
            shutil.rmtree(wt, ignore_errors=True)
    wt.parent.mkdir(parents=True, exist_ok=True)
    aw = subprocess.run(["git", "-C", repo, "worktree", "add", "--detach", str(wt), exp["main"]], capture_output=True, text=True, timeout=60, creationflags=NO_WIN)
    if aw.returncode != 0:
        sys.stdout.write(json.dumps({"aborted": "worktree_add_failed", "rc": aw.returncode, "err": _clean(aw.stderr, 260)}) + "\n")
        return 0
    merge_targets = [exp["feat/comm-transport-v2-hrn5"], exp["feat/diagnostics-hccl-probe"], exp["feat/straggler-offline-cli"]]
    mr = subprocess.run(
        ["git", "-C", str(wt), "-c", "user.name=verify", "-c", "user.email=verify@local", "merge", "--no-edit", *merge_targets],
        capture_output=True, text=True, timeout=90, creationflags=NO_WIN,
    )
    unmerged = subprocess.run(["git", "-C", str(wt), "diff", "--name-only", "--diff-filter=U"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN).stdout.strip()
    if mr.returncode != 0 or unmerged:
        sys.stdout.write(json.dumps({"aborted": "merge_conflict", "rc": mr.returncode, "unmerged": unmerged, "err": _clean(mr.stderr, 260)}) + "\n")
        return 0
    merge_sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN).stdout.strip()
    parents = subprocess.run(["git", "-C", str(wt), "show", "-s", "--format=%P", "HEAD"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN).stdout.strip().split()
    dstat = subprocess.run(["git", "-C", str(wt), "diff", "--shortstat", exp["main"], "HEAD"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN).stdout.strip()

    tgz_local = out_dir / "tilexr-up5pr-src.tar.gz"
    gar = subprocess.run(["git", "-C", str(wt), "archive", "--format=tar.gz", merge_sha, "-o", str(tgz_local)], capture_output=True, text=True, timeout=120, creationflags=NO_WIN)
    if gar.returncode != 0 or not tgz_local.is_file():
        sys.stdout.write(json.dumps({"aborted": "git_archive_failed", "rc": gar.returncode, "err": _clean(gar.stderr, 240)}) + "\n")
        return 0
    src_raw = tgz_local.read_bytes()
    src_sha = hashlib.sha256(src_raw).hexdigest()

    # 3) Stream source to build notebook & run Step 1+2 + OBS cleanup
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
        "-o", "LogLevel=ERROR",
    ]
    c_ssh = [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}"]
    tmp_base = args["tmp_base"]
    tmp_tgz = f"{tmp_base}/tilexr-src.tar.gz"
    subprocess.run(c_ssh + [f"mkdir -p {shlex.quote(tmp_base)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
    with tgz_local.open("rb") as ft:
        up = subprocess.run(c_ssh + [f"cat > {shlex.quote(tmp_tgz)}"], stdin=ft, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up.returncode != 0:
            sys.stdout.write(json.dumps({"aborted": "src_upload_failed", "rc": up.returncode, "err": _clean(up.stderr.decode("utf-8", "replace"), 200)}) + "\n")
            return 0

    cfg_b64 = base64.b64encode(json.dumps({
        "tmp_base": tmp_base, "tmp_tgz": tmp_tgz, "expected_src_sha": src_sha,
        "sfs_verbs": args["sfs_verbs"], "sfs_drv": args["sfs_drv"],
        "python_bin": args["python_bin"], "version": args["version"],
        "obs_needle": args.get("obs_needle", ""),
    }).encode("utf-8")).decode("ascii")
    rb = subprocess.run(c_ssh + [f"{args['python_bin']} -B - {cfg_b64}"], input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=1050, creationflags=NO_WIN)
    so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BUP5\n" not in so or "EUP5" not in so:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    res = json.loads(so.split("BUP5\n", 1)[1].split("EUP5", 1)[0].strip())
    res["green_obs_cleanup"] = green_obs_cleanup
    res["merge"] = {"base": exp["main"], "merge_sha": merge_sha, "parents": parents, "anc_ok": anc_ok, "diff_shortstat": dstat, "conflicts": 0}
    res["src_archive"] = {"path": str(tgz_local), "size": len(src_raw), "sha256": src_sha}

    if "wheel" in res and res.get("have_ibverbs_header") and res.get("rdma_on"):
        whl_dst = out_dir / res["wheel"]["name"]
        ok_w, w_sz, w_sha = _pull_file(c_ssh, args["python_bin"], res["wheel"]["path"], whl_dst)
        cc_dst = out_dir / "CMakeCache.txt"
        ok_c, _, c_sha = _pull_file(c_ssh, args["python_bin"], res["cache_path"], cc_dst)
        res["green_archive"] = {"path": str(whl_dst), "size": w_sz, "sha256": w_sha, "sha_match": (ok_w and w_sha == res["wheel"]["sha256"]), "cache_ok": ok_c}
        aud_dst = out_dir / "audit.json"
        aud_dst.write_text(json.dumps(res, indent=2), encoding="utf-8")
        a_sha = hashlib.sha256(aud_dst.read_bytes()).hexdigest()
        sums = [f"{src_sha}  {tgz_local.name}", f"{w_sha}  {whl_dst.name}", f"{a_sha}  {aud_dst.name}"]
        if ok_c:
            sums.append(f"{c_sha}  {cc_dst.name}")
        (out_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    # 4) Quick TCP reachability check on known 950DT ports for Step 3 planning
    if args.get("probe_ports"):
        res["other_ports"] = _probe_tcp(args["entry_host"], args["probe_ports"])

    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
