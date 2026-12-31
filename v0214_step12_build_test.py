#!/usr/bin/env python3
"""v0.2.14 (e4f9c320) Step 1+2: IBVERBS=1 + RESIDENT_LINK=ON build, 5-lib/4-kernel/control_plane audit, dual archive, 14/14 regression + [32K-BENCH], ABI smoke, optional flat compat replay."""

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

REMOTE_PY = r"""import base64, hashlib, json, os, re, shutil, subprocess, sys, tarfile, time, zipfile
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

assert hashlib.sha256(tgz.read_bytes()).hexdigest() == expected_src_sha
verbs_inc = sfs_verbs / "usr/include"
ibv_ext_dir = sfs_drv / "include"
if not (verbs_inc / "infiniband/verbs.h").is_file():
    print("B0214"); print(json.dumps({"aborted": "verbs_h_missing"})); print("E0214"); sys.exit(0)
if not (ibv_ext_dir / "ibv_extend.h").is_file():
    print("B0214"); print(json.dumps({"aborted": "ibv_extend_h_missing"})); print("E0214"); sys.exit(0)

src, bld, inst, dist, ov, unp = [base / n for n in ("src", "bld", "inst", "dist", "py_overlay", "unp")]
for d in (src, bld, inst, dist, ov, unp):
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
    "-DTILEXR_BUILD_RDMA=ON",
    "-DTILEXR_BUILD_RESIDENT_LINK=ON",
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
    "uid": os.getuid(),
    "host": os.uname().nodename,
    "cfg_rc": rc_cfg.returncode,
    "cfg_lines": [l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines() if any(k in l.lower() for k in ("verbs", "ibv", "rdma", "resident", "link", "dav-", "soc ", "probe", "error"))][:18],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1200:]
    print("B0214"); print(json.dumps(out)); print("E0214"); sys.exit(0)

cache_txt = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
out["cache_lines"] = [l.strip() for l in cache_txt.splitlines() if any(k in l for k in ("TILEXR_HAVE_IBV", "TILEXR_BUILD_RDMA:", "TILEXR_BUILD_RESIDENT_LINK:", "TILEXR_BUILD_COLLECTIVES:", "TILEXR_IBV_EXTEND_INCLUDE:"))]
out["have_ibverbs_header"] = ("TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in cache_txt)
out["have_ibv_extend_header"] = ("TILEXR_HAVE_IBV_EXTEND_HEADER:INTERNAL=1" in cache_txt)
out["resident_link_on"] = ("TILEXR_BUILD_RESIDENT_LINK:BOOL=ON" in cache_txt)
out["collectives_off"] = ("TILEXR_BUILD_COLLECTIVES:BOOL=OFF" in cache_txt)
if not (out["have_ibverbs_header"] and out["have_ibv_extend_header"] and out["resident_link_on"] and out["collectives_off"]):
    out["aborted"] = "cmake_gate_failed"
    print("B0214"); print(json.dumps(out)); print("E0214"); sys.exit(0)

ncpu = max(8, min(32, os.cpu_count() or 16))
rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel {ncpu}", t=540)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1400:]
    print("B0214"); print(json.dumps(out)); print("E0214"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-700:]
    print("B0214"); print(json.dumps(out)); print("E0214"); sys.exit(0)

rc_whl = run_sh(env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version {ver}", t=120)
out["whl_rc"] = rc_whl.returncode
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    out["whl_tail"] = ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-600:]
    print("B0214"); print(json.dumps(out)); print("E0214"); sys.exit(0)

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

probe_obj_hits = list(unp.rglob("tilexr_alltoall_a5_probe_kernel.o"))
probe_obj_audit = {"found": bool(probe_obj_hits)}
if probe_obj_hits:
    po = probe_obj_hits[0]
    probe_obj_audit["size"] = po.stat().st_size
    probe_obj_audit["sha12"] = hashlib.sha256(po.read_bytes()).hexdigest()[:12]
    rs = run_sh(env_prefix + f"readelf -sW {str(po)!r}", t=20).stdout
    st = run_sh(f"strings {str(po)!r}", t=20).stdout
    probe_obj_audit["has_sym_TileXRAllToAllA5ProbeKernel"] = ("TileXRAllToAllA5ProbeKernel" in rs or "TileXRAllToAllA5ProbeKernel" in st)

req_probe_syms = (
    "TileXRProbePublish", "TileXRProbePublishGlobal", "TileXRProbeSetEnabled", "TileXRProbeIsEnabled",
    "TileXRProbeVisitGroups", "TileXRProbeRetire", "TileXRProbeStartStep", "TileXRProbeRotate",
)
req_link_syms = ("TxrLinkInitAndPrime", "TxrLinkRunBatch", "TxrLinkDestroy")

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
        "has_origin": any("$ORIGIN" in x for x in rpaths),
        "has_devlib": any("devlib" in x for x in rpaths),
        "missing": missing,
    }
    if so_p.name == "libtile-comm.so":
        st_tc = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_RDMA_selected"] = ("RDMA selected" in st_tc)
        info["has_str_Auto_discovered_RDMA"] = ("Auto-discovered RDMA NIC" in st_tc)
        info["nm_TxrLinkBatchCommInit"] = bool(re.search(r"\bTxrLinkBatchCommInit\b", nm_r))
        info["nm_TxrLinkBatchCommInitWithListener"] = bool(re.search(r"\bTxrLinkBatchCommInitWithListener\b", nm_r))
    elif so_p.name == "libtilexr-diagnostics.so":
        info["nm_TileXRModelUpdateGlobal"] = ("TileXRModelUpdateGlobal" in nm_r)
    elif so_p.name == "libtilexr_hccl_probe.so":
        probes = [s for s in req_probe_syms if s in nm_r]
        st_pr = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["probe_symbols_n"] = len(probes)
        info["probe_symbols_all"] = sorted(set(re.findall(r"\bTileXRProbe[A-Za-z0-9_]*\b", nm_r)))
        info["has_str_EVERY"] = ("TILEXR_HCCL_PROBE_EVERY" in st_pr)
        info["has_str_FORMAT"] = ("TILEXR_HCCL_PROBE_FORMAT" in st_pr)
    elif so_p.name == "libtilexr-link.so":
        info["link_syms"] = {s: bool(re.search(rf"\b{s}\b", nm_r)) for s in req_link_syms}
        info["txr_link_all_syms"] = sorted(set(re.findall(r"\bTxrLink[A-Za-z0-9_]*\b", nm_r)))
        info["txr_link_test_syms"] = [s for s in info["txr_link_all_syms"] if s.startswith("TxrLinkTest")]
    so_audit[so_p.name] = info

dl_py = (
    "import ctypes; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "names = ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so','libtilexr-link.so'); "
    "res = {n: ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE') for n in names}; "
    "print('DL=' + str(res))"
)
dl_r = run_sh(ld_env + f"{py_exe!r} -B -c {dl_py!r}", t=30)

out["wheel"] = {
    "name": whl.name, "path": str(whl), "size": len(raw), "sha256": wsha,
    "entry_count": len(names), "so_count": len(so_entries), "o_count": len(o_entries),
    "o_names": [Path(n).name for n in o_entries],
    "has_control_plane": any(n.endswith("/control_plane.py") for n in names),
    "has_host_tcp": any("_host_tcp.py" in n for n in names),
    "probe_obj_audit": probe_obj_audit,
    "metadata_version": next((ln.split(":", 1)[1].strip() for ln in meta_txt.splitlines() if ln.startswith("Version:")), ""),
    "so_audit": so_audit,
    "dlopen_rc": dl_r.returncode,
    "dlopen_out": next((l for l in (dl_r.stdout or "").splitlines() if l.startswith("DL=")), ""),
}
out["cache_path"] = str(bld / "CMakeCache.txt")

# Persist to SFS (ma-user owned)
sfs_dists.mkdir(parents=True, exist_ok=True)
sfs_bld_arch.mkdir(parents=True, exist_ok=True)
tmp_whl = sfs_dists / (whl.name + ".tmp")
shutil.copy2(whl, tmp_whl)
os.replace(tmp_whl, sfs_dists / whl.name)
(sfs_dists / (whl.name + ".sha256")).write_text(f"{wsha}  {whl.name}\n", encoding="utf-8")
tmp_cc = sfs_bld_arch / "CMakeCache.txt.tmp"
shutil.copy2(bld / "CMakeCache.txt", tmp_cc)
os.replace(tmp_cc, sfs_bld_arch / "CMakeCache.txt")
out["sfs_wheel"] = str(sfs_dists / whl.name)

# Step 2a: isolated --target install + ALL 14 suites (0 skip)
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
env_p["ASCEND_VISIBLE_DEVICES"] = ""
env_p["CUDA_VISIBLE_DEVICES"] = ""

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

bench_lines = []
highlights = {}
highlight_keys = (
    "test_distributed_segments_gloo",
    "test_32768_rank_topology_clock_link_and_4096_host_summarize_segment",
    "test_targeted_analyze_hccl_and_export_perfetto_ranks_only_open_target_tar",
)

ut_mods = [
    ("tests.diagnostics.integration.test_compact_v3", "integration"),
    ("tests.diagnostics.integration.test_training_session", "integration"),
    ("tests.diagnostics.integration.test_phase2a_dynamic", "integration"),
    ("tests.diagnostics.integration.test_hierarchical_clock", "integration"),
    ("tests.diagnostics.integration.test_pangu_probe_step", "integration"),
    ("tests.diagnostics.unit.test_clock_residual", "unit"),
    ("tests.diagnostics.integration.test_link_topology", "integration"),
    ("tests.diagnostics.integration.test_link_analysis", "integration"),
    ("tests.diagnostics.integration.test_link_check_session", "integration"),
    ("tests.diagnostics.integration.test_scale_32k", "integration"),
]
step2 = {}
for mod, sub in ut_mods:
    tn = mod.split(".")[-1]
    ts = time.monotonic()
    r = subprocess.run([py_exe, "-B", "-c", runner_snip, str(src), mod, sub, str(ov)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=300)
    dt = round(time.monotonic() - ts, 3)
    comb = ((r.stdout or "") + "\n" + (r.stderr or "")).replace("\r", "")
    for l in comb.splitlines():
        if "[32K-BENCH]" in l:
            bench_lines.append(l.strip()[:300])
        for hk in highlight_keys:
            if hk in l:
                highlights[hk] = l.strip()[:180]
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED ("))
    skips = [l.strip()[:120] for l in comb.splitlines() if " ... skipped " in l]
    step2[tn] = {"rc": r.returncode, "wall_s": dt, "summary": ran[:180], "skips": skips[:4], "tail": [l.strip()[:140] for l in comb.splitlines() if l.strip()][-6:] if r.returncode != 0 else []}

ts = time.monotonic()
rp = subprocess.run([py_exe, "-B", "tests/diagnostics/integration/test_probe_segments.py", "-v"], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=240)
dt = round(time.monotonic() - ts, 3)
pcomb = ((rp.stdout or "") + "\n" + (rp.stderr or "")).replace("\r", "")
for l in pcomb.splitlines():
    for hk in highlight_keys:
        if hk in l:
            highlights[hk] = l.strip()[:180]
step2["test_probe_segments"] = {
    "rc": rp.returncode, "wall_s": dt,
    "summary": " | ".join(l.strip() for l in pcomb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or l.startswith("FAILED (")),
    "n_ok": sum(1 for l in pcomb.splitlines() if l.strip().endswith("... ok")),
    "skips": [l.strip()[:120] for l in pcomb.splitlines() if " ... skipped " in l],
    "tail": [l.strip()[:140] for l in pcomb.splitlines() if l.strip()][-6:] if rp.returncode != 0 else [],
}

for script_name in ("test_hccl_probe_analysis.py", "test_perfetto_export.py", "test_timestamp_analysis.py"):
    sp = src / "tests/diagnostics/integration" / script_name
    ts = time.monotonic()
    rs = subprocess.run([py_exe, "-B", str(sp), str(cli_exe)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
    dt = round(time.monotonic() - ts, 3)
    scomb = ((rs.stdout or "") + "\n" + (rs.stderr or "")).replace("\r", "")
    step2[script_name.replace(".py", "")] = {
        "rc": rs.returncode, "wall_s": dt,
        "summary": " | ".join(l.strip()[:80] for l in scomb.splitlines() if l.startswith("Ran ") or l.strip() in ("OK", "PASS") or "passed" in l.lower())[:140],
        "tail": [l.strip()[:140] for l in scomb.splitlines() if l.strip()][-6:] if rs.returncode != 0 else [],
    }
out["step2"] = step2
out["bench_32k"] = bench_lines
out["highlighted_tests"] = highlights

# Step 2b: aarch64 CtypesLinkBackend ABI smoke
abi_code = r'''
import ctypes as ct, json, socket
from tilexr_straggler.link_check import CtypesLinkBackend, TxrLinkInitOptions, TXR_LINK_ABI_VERSION, _encode_layers
from tilexr_straggler.link_topology import build_link_plan

bk = CtypesLinkBackend()
lib = bk._bind()
rows128 = [{"rank": r, "device": r % 8, "host": f"s{r//8}", "chassis": f"c{r//64}", "pod": "sp0"} for r in range(128)]
plan_r0 = build_link_plan(rows128, 0, profile="full7", include_round_robin_16p=True)
plan_r1 = build_link_plan(rows128, 1, profile="full7", include_round_robin_16p=True)
g0 = (ct.c_int32 * len(plan_r0.domain_global_ranks))(*plan_r0.domain_global_ranks)
sp0, nsp0, pr0, npr0 = _encode_layers(plan_r0.all_prime_layers)
g1 = (ct.c_int32 * len(plan_r1.domain_global_ranks))(*plan_r1.domain_global_ranks)
sp1, nsp1, pr1, npr1 = _encode_layers(plan_r1.all_prime_layers)
h = ct.c_void_p(0)

def _mk(flags, lfd, sz=None):
    return TxrLinkInitOptions(ct.sizeof(TxrLinkInitOptions) if sz is None else sz, flags, 1 << 30, ct.c_void_p(0), lfd, 0, None, (ct.c_uint64 * 4)(0,0,0,0))

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    lfd = sock.fileno()
    res = {
        "abi_version": TXR_LINK_ABI_VERSION,
        "opts_size": ct.sizeof(TxrLinkInitOptions),
        "rc_bad_abi": lib.TxrLinkInitAndPrime(999, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(0, -1)), ct.byref(h)),
        "rc_bad_sz": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(0, -1, sz=16)), ct.byref(h)),
        "rc_lfd_neg2": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(0, -2)), ct.byref(h)),
        "rc_r1_live_fd": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 1, 128, g1, sp1, nsp1, pr1, npr1, ct.byref(_mk(0, lfd)), ct.byref(h)),
        "rc_lfd_neg1_f0": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(0, -1)), ct.byref(h)),
        "rc_lfd_neg1_f32": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(32, -1)), ct.byref(h)),
        "rc_r0_live_fd_f0": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(0, lfd)), ct.byref(h)),
        "rc_r0_live_fd_f32": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(32, lfd)), ct.byref(h)),
        "rc_32_or_16": lib.TxrLinkInitAndPrime(TXR_LINK_ABI_VERSION, 0, 128, g0, sp0, nsp0, pr0, npr0, ct.byref(_mk(32 | 16, -1)), ct.byref(h)),
        "handle_after": int(h.value or 0),
    }
finally:
    sock.close()
print(json.dumps(res))
'''
ra = subprocess.run([py_exe, "-B", "-c", abi_code], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=30)
if ra.returncode == 0 and (ra.stdout or "").strip().splitlines():
    out["abi_smoke"] = json.loads(ra.stdout.strip().splitlines()[-1])
else:
    out["abi_smoke"] = {"rc": ra.returncode, "out": (ra.stdout or "")[-200:], "err": (ra.stderr or "")[-240:]}

# Step 2c: try read-only flat host_tar compat replay on SFS (skip gracefully on PermissionError)
compat = {"attempted": False}
compat_root = cfg.get("compat_segments_root")
if compat_root:
    compat["attempted"] = True
    try:
        sr = Path(compat_root)
        segs = sorted(sd for ident in sr.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
        if len(segs) >= 2:
            sd0, sd1 = segs[0], segs[1]
            rs = subprocess.run([str(cli_exe), "summarize-segment", str(sd1)], env=env_p, capture_output=True, text=True, timeout=60)
            rl = subprocess.run([str(cli_exe), "analyze-link", str(sd1), "--baseline-segment", str(sd0)], env=env_p, capture_output=True, text=True, timeout=90)
            rh = subprocess.run([str(cli_exe), "analyze-hccl", str(sd1), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], env=env_p, capture_output=True, text=True, timeout=120)
            compat.update({
                "ok": (rs.returncode == 0 and rl.returncode == 0 and rh.returncode == 0),
                "summ_rc": rs.returncode, "link_rc": rl.returncode, "hccl_rc": rh.returncode,
            })
            if rs.returncode == 0:
                sj = json.loads(rs.stdout)
                compat["n_node_summaries"] = sj.get("n_node_summaries")
                compat["n_link_domains"] = len(((sj.get("link_check") or {}).get("domains") or []))
            if rl.returncode == 0:
                lj = json.loads(rl.stdout)
                compat["link_healthy"] = lj.get("healthy")
            if rh.returncode == 0:
                hj = json.loads(rh.stdout)
                compat["hccl_status"] = hj.get("status")
                compat["hccl_selected_ranks"] = hj.get("selected_ranks")
        else:
            compat["skipped"] = f"found_{len(segs)}_segs"
    except PermissionError:
        compat["skipped"] = "permission_denied"
    except Exception as exc:
        compat["skipped"] = f"{type(exc).__name__}: {str(exc)[:120]}"
out["compat_replay"] = compat

(sfs_bld_arch / "audit.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
print("B0214")
print(json.dumps(out))
print("E0214")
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    repo_dir = args["green_repo_dir"]
    branch = args["branch"]
    exp_sha = args["expected_commit"]
    out_dir = Path(args["green_out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    fr = subprocess.run(["git", "-C", repo_dir, "fetch", "origin", branch], capture_output=True, text=True, timeout=120, creationflags=NO_WIN)
    if fr.returncode != 0:
        sys.stdout.write(json.dumps({"aborted": "git_fetch_failed", "rc": fr.returncode, "err": _clean(fr.stderr, 260)}) + "\n")
        return 0
    fhead = subprocess.run(["git", "-C", repo_dir, "rev-parse", "FETCH_HEAD"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN).stdout.strip()
    if fhead != exp_sha:
        sys.stdout.write(json.dumps({"aborted": "sha_mismatch", "fetch_head": fhead, "expected": exp_sha}) + "\n")
        return 0

    tgz_local = out_dir / "tilexr-src.tar.gz"
    ar = subprocess.run(["git", "-C", repo_dir, "archive", "--format=tar.gz", exp_sha, "-o", str(tgz_local)], capture_output=True, text=True, timeout=120, creationflags=NO_WIN)
    if ar.returncode != 0 or not tgz_local.is_file():
        sys.stdout.write(json.dumps({"aborted": "git_archive_failed", "rc": ar.returncode, "err": _clean(ar.stderr, 240)}) + "\n")
        return 0
    src_raw = tgz_local.read_bytes()
    src_sha = hashlib.sha256(src_raw).hexdigest()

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
            sys.stdout.write(json.dumps({"aborted": "src_upload_failed", "rc": up.returncode}) + "\n")
            return 0

    cfg_b64 = base64.b64encode(json.dumps({
        "tmp_base": tmp_base, "tmp_tgz": tmp_tgz, "expected_src_sha": src_sha,
        "sfs_verbs": args["sfs_verbs"], "sfs_drv": args["sfs_drv"],
        "sfs_dists": args["sfs_dists"], "sfs_bld_arch": args["sfs_bld_arch"],
        "python_bin": args["python_bin"], "version": args["version"],
        "compat_segments_root": args.get("compat_segments_root"),
    }).encode("utf-8")).decode("ascii")
    rb = subprocess.run(c_ssh + [f"{args['python_bin']} -B - {cfg_b64}"], input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=960, creationflags=NO_WIN)
    so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
    if "B0214\n" not in so or "E0214" not in so:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": rb.returncode, "err": _clean(rb.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    res = json.loads(so.split("B0214\n", 1)[1].split("E0214", 1)[0].strip())
    res["fetch_head"] = fhead
    res["src_archive"] = {"path": str(tgz_local), "size": len(src_raw), "sha256": src_sha}

    if "wheel" in res and res.get("have_ibverbs_header") and res.get("resident_link_on"):
        whl_dst = out_dir / res["wheel"]["name"]
        ok_w, w_sz, w_sha = _pull_file(c_ssh, args["python_bin"], res["wheel"]["path"], whl_dst)
        assert ok_w and w_sha == res["wheel"]["sha256"]
        cc_dst = out_dir / "CMakeCache.txt"
        ok_c, _, c_sha = _pull_file(c_ssh, args["python_bin"], res["cache_path"], cc_dst)
        res["green_archive"] = {"path": str(whl_dst), "size": w_sz, "sha256": w_sha, "sha_match": True, "cache_ok": ok_c}
        aud_dst = out_dir / "audit.json"
        aud_dst.write_text(json.dumps(res, indent=2), encoding="utf-8")
        a_sha = hashlib.sha256(aud_dst.read_bytes()).hexdigest()
        sums = [f"{src_sha}  {tgz_local.name}", f"{w_sha}  {whl_dst.name}", f"{a_sha}  {aud_dst.name}"]
        if ok_c:
            sums.append(f"{c_sha}  {cc_dst.name}")
        (out_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
