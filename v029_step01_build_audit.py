#!/usr/bin/env python3
"""Step 0+1 for v0.2.9 (8f0c84d6): probe clusters, full clean C++14 rebuild of aarch64 0.2.9 wheel, full audit."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import json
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

PEER_BUILD_PY = r"""import base64, glob, hashlib, json, os, re, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tgz = Path(cfg["tgz"])
base = Path(cfg["base"])
ver = cfg["version"]
src = base / "src"
bld = base / "bld"
inst = base / "inst"
dist = base / "dist"
for d in (src, bld, inst, dist):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

# Locate verbs-sdk & driver-sdk from reference CMakeCache or /tmp fallback
ref_cache = Path(cfg["ref_cache"])
verbs_inc = ""
ibv_ext = ""
if ref_cache.is_file():
    for ln in ref_cache.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("CMAKE_CXX_FLAGS:STRING="):
            m = re.search(r"-I([^\s]+verbs-sdk[^\s]*)", ln)
            if m:
                verbs_inc = m.group(1)
        if ln.startswith("TILEXR_IBV_EXTEND_INCLUDE:PATH="):
            ibv_ext = ln.split("=", 1)[1].strip()
if not (verbs_inc and (Path(verbs_inc) / "infiniband/verbs.h").is_file()):
    cands = sorted(glob.glob("/tmp/*/verbs-sdk/usr/include/infiniband/verbs.h"))
    if cands:
        verbs_inc = str(Path(cands[0]).parents[1])
if not (ibv_ext and Path(ibv_ext).is_dir()):
    dc = sorted(glob.glob("/tmp/*/driver-sdk/include"))
    if dc:
        ibv_ext = dc[0]

def run_sh(cmd, t=420):
    return subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)

tests_list = sorted(str(p.relative_to(src)) for p in (src / "tests/diagnostics").rglob("test_*.py")) if (src / "tests/diagnostics").is_dir() else []
if not (verbs_inc and (Path(verbs_inc) / "infiniband/verbs.h").is_file()):
    print("BBP")
    print(json.dumps({"aborted": "verbs_sdk_missing", "verbs_inc": verbs_inc, "ibv_ext": ibv_ext}))
    print("EBP")
    sys.exit(0)

shim = base / "driver_shim"
drv_export = ""
if not os.access("/usr/local/Ascend/driver/kernel/inc", os.R_OK):
    if shim.exists():
        shutil.rmtree(shim)
    (shim / "kernel").mkdir(parents=True, exist_ok=True)
    os.symlink("/usr/local/Ascend/driver/lib64", shim / "lib64")
    cann_drv_inc = "/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver"
    if Path(cann_drv_inc).is_dir():
        os.symlink(cann_drv_inc, shim / "kernel/inc")
        drv_export = f"export ASCEND_DRIVER_PATH={str(shim)!r}; "

py_exe = cfg["peer_python"]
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
    "ibv_ext": ibv_ext,
    "tests_list": tests_list,
    "cfg_rc": rc_cfg.returncode,
    "cfg_ibv_line": [l.strip()[:140] for l in ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or "")).splitlines() if any(k in l.lower() for k in ("verbs", "rdma", "soc ", "dav-", "error"))][:12],
}
if rc_cfg.returncode != 0:
    out["cfg_tail"] = ((rc_cfg.stdout or "") + "\n" + (rc_cfg.stderr or ""))[-1200:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

gen_cache = (bld / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
have_hdr = "TILEXR_HAVE_IBVERBS_HEADER:INTERNAL=1" in gen_cache
out["have_ibverbs_header"] = have_hdr
if not have_hdr:
    out["aborted"] = "ibverbs_header_not_detected"
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_bld = run_sh(env_prefix + f"cmake --build {str(bld)!r} --parallel 32", t=420)
out["bld_rc"] = rc_bld.returncode
if rc_bld.returncode != 0:
    out["bld_tail"] = ((rc_bld.stdout or "") + "\n" + (rc_bld.stderr or ""))[-1500:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_ins = run_sh(env_prefix + f"cmake --install {str(bld)!r}", t=120)
out["ins_rc"] = rc_ins.returncode
if rc_ins.returncode != 0:
    out["ins_tail"] = ((rc_ins.stdout or "") + "\n" + (rc_ins.stderr or ""))[-800:]
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

rc_whl = run_sh(env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(inst)!r} --output-dir {str(dist)!r} --version {ver}", t=120)
out["whl_rc"] = rc_whl.returncode
out["whl_tail"] = ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-500:]
whls = sorted(dist.glob("*.whl"))
if rc_whl.returncode != 0 or not whls:
    print("BBP"); print(json.dumps(out)); print("EBP"); sys.exit(0)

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
        "probe_symbols": probes,
        "probe_symbols_all7": (len(probes) == 7),
        "has_legacy_TileXRProbePublish": bool(re.search(r"\bTileXRProbePublish\b", nm_r)),
    }
    if so_p.name == "libtilexr_hccl_probe.so":
        st_out = run_sh(f"strings {str(so_p)!r}", t=20).stdout
        info["has_str_TILEXR_HCCL_PROBE_EVERY"] = ("TILEXR_HCCL_PROBE_EVERY" in st_out)
        info["has_str_TILEXR_HCCL_PROBE_FORMAT"] = ("TILEXR_HCCL_PROBE_FORMAT" in st_out)
    so_audit[so_p.name] = info

dl_py = (
    "import ctypes; from pathlib import Path; "
    f"ld = Path({str(lib_dir)!r}); "
    "res = {n: ('OK' if ctypes.CDLL(str(ld/n), mode=ctypes.RTLD_GLOBAL) else 'NONE') for n in ('libtile-comm.so','libtilexr-diagnostics.so','libtilexr-clock.so','libtilexr_hccl_probe.so')}; "
    "print('DL=' + str(res))"
)
dl_r = run_sh(ld_env + f"{py_exe!r} -B -c {dl_py!r}", t=30)

# Quick API inspection of v0.2.9 segments.py / training.py for Step 3 wrapper accuracy
sg_p = unp / "tilexr_straggler/segments.py"
tr_p = unp / "tilexr_straggler/training.py"
sg_txt = sg_p.read_text(encoding="utf-8", errors="replace") if sg_p.is_file() else ""
tr_txt = tr_p.read_text(encoding="utf-8", errors="replace") if tr_p.is_file() else ""
sg_defs = [l.strip() for l in sg_txt.splitlines() if l.strip().startswith("def ")]
tr_sig_start = tr_txt.find("def training_session(")
tr_sig = tr_txt[tr_sig_start:tr_sig_start + 500] if tr_sig_start >= 0 else ""

out["wheel"] = {
    "name": whl.name,
    "path": str(whl),
    "size": len(raw),
    "sha256": wsha,
    "entry_count": len(names),
    "entries": names,
    "has_host_tcp": any("_host_tcp.py" in n for n in names),
    "metadata_version": next((ln.split(":", 1)[1].strip() for ln in meta_txt.splitlines() if ln.startswith("Version:")), ""),
    "so_audit": so_audit,
    "dlopen_rc": dl_r.returncode,
    "dlopen_out": (dl_r.stdout or "").strip()[-300:],
    "dlopen_err": (dl_r.stderr or "").strip()[-300:],
}
out["v029_api"] = {
    "sg_defs": sg_defs[:20],
    "tr_training_session_sig": tr_sig,
    "has_allow_control": "allow_control" in sg_txt,
    "has_auto_recal": "auto_recalibrate_interval_s" in sg_txt,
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


def _clean(text: object, limit: int = 500) -> str:
    s = CTRL_RE.sub("?", str(text).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def _tcp_open(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        key_path = args["key_path"]
        entry_host = args["entry_host"]
        opts = [
            "-F", "none", "-T", "-i", key_path,
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=15",
            "-o", "LogLevel=ERROR",
        ]

        # Step 0: probe multi-node root jobs
        job_ports = args.get("job_ports", [])
        def _chk_job(port):
            ok, msg = _tcp_open(entry_host, int(port), 3.0)
            if not ok:
                return str(port), {"reachable": False, "tcp": msg}
            code = (
                "import concurrent.futures, json, os, subprocess\n"
                "from pathlib import Path\n"
                "vc=[h.strip() for h in os.environ.get('VC_WORKER_HOSTS','').split(',') if h.strip()]\n"
                "def one(it):\n"
                "  i,h=it\n"
                "  av=['python3','-B','-c',\"import subprocess;s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout;print('ID'+str(sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)))\"]\n"
                "  if i!=0: av=['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','2222','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=6','-o','LogLevel=ERROR',f'root@{h}',av[3]]\n"
                "  r=subprocess.run(av,capture_output=True,text=True,timeout=15)\n"
                "  idn=next((int(l[2:]) for l in (r.stdout or '').splitlines() if l.startswith('ID') and l[2:].isdigit()),-1)\n"
                "  return idn\n"
                "idles=list(concurrent.futures.ThreadPoolExecutor(max_workers=max(1,len(vc))).map(one,list(enumerate(vc)))) if vc else [one((0,''))]\n"
                "print('BJ'+json.dumps({'host':os.uname().nodename.split('.')[0],'n_workers':len(idles),'idle8_workers':sum(1 for x in idles if x==8),'idles':idles,'sfsturbo':Path('/mnt/sfsturbo/tilexr').is_dir()}))\n"
            )
            rc = subprocess.run(
                [ssh_bin, *opts, "-p", str(int(port)), f"root@{entry_host}", "python3 -B -"],
                input=code, capture_output=True, text=True, timeout=40, creationflags=NO_WIN,
            )
            so = (rc.stdout or "").replace("\r", "")
            if "BJ{" in so:
                d = json.loads(so.split("BJ", 1)[1].splitlines()[0].strip())
                return str(port), {"reachable": True, "ssh_ok": True, **d}
            return str(port), {"reachable": True, "ssh_ok": False, "rc": rc.returncode}

        jobs_status = {}
        if job_ports:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(job_ports)) as ex:
                jobs_status = dict(ex.map(_chk_job, job_ports))

        # Step 1a: fetch branch on green & verify exact SHA
        repo = Path(args["green_repo"])
        branch = args["branch"]
        prev_sha = args["prev_sha"]
        expected_sha = args["expected_sha"]
        out_dir = Path(args["green_out_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        res = {"jobs_status": jobs_status}

        gf = subprocess.run(["git", "-C", str(repo), "fetch", "origin", branch], capture_output=True, text=True, timeout=90, creationflags=NO_WIN)
        res["git_fetch_rc"] = gf.returncode
        if gf.returncode != 0:
            res["git_fetch_err"] = _clean(gf.stderr, 300)
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        actual_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "FETCH_HEAD"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN).stdout.strip()
        res["fetch_head"] = actual_sha
        if actual_sha != expected_sha:
            res["aborted"] = "sha_mismatch"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        gd = subprocess.run(["git", "-C", str(repo), "diff", "--stat", f"{prev_sha}..{expected_sha}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        res["diff_stat_tail"] = _clean(gd.stdout, 600)

        tgz_local = out_dir / "tilexr-src.tar.gz"
        ga = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar.gz", "-o", str(tgz_local), expected_sha], capture_output=True, text=True, timeout=60, creationflags=NO_WIN)
        if ga.returncode != 0 or not tgz_local.is_file():
            res["aborted"] = "archive_failed"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        res["archive"] = {"path": str(tgz_local), "size": tgz_local.stat().st_size, "sha256": _sha256(tgz_local)}

        # Step 1b: full clean rebuild on peer & audit
        p_ssh = [ssh_bin, *opts, "-p", str(int(args["peer_port"])), f"{args['peer_user']}@{entry_host}"]
        p_base = args["peer_base"]
        p_tgz = f"{p_base}/tilexr-src.tar.gz"
        subprocess.run(p_ssh + [f"mkdir -p {shlex.quote(p_base)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
        with tgz_local.open("rb") as f_in:
            up = subprocess.run(p_ssh + [f"cat > {shlex.quote(p_tgz)}"], stdin=f_in, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up.returncode != 0:
            res["aborted"] = "peer_upload_failed"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        cfg_b64 = base64.b64encode(json.dumps({
            "tgz": p_tgz,
            "base": p_base,
            "ref_cache": args["ref_cache"],
            "peer_python": args["peer_python"],
            "version": args["version"],
        }).encode("utf-8")).decode("ascii")
        rb = subprocess.run(p_ssh + [f"python3 -B - {cfg_b64}"], input=PEER_BUILD_PY.encode("utf-8"), capture_output=True, timeout=660, creationflags=NO_WIN)
        so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BBP\n" not in so or "EBP" not in so:
            res["aborted"] = "peer_build_parse_fail"
            res["rc"] = rb.returncode
            res["err"] = _clean(rb.stderr.decode("utf-8", "replace"), 300)
            res["tail"] = _clean(so[-350:], 350)
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        bres = json.loads(so.split("BBP\n", 1)[1].split("EBP", 1)[0].strip())
        res.update(bres)

        if "wheel" in bres:
            rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(bres['wheel']['path'])}"], input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BW_B64\n" in pso and "EW_B64" in pso:
                raw = base64.b64decode(pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", ""))
                got_sha = hashlib.sha256(raw).hexdigest()
                assert got_sha == bres["wheel"]["sha256"], "wheel sha mismatch"
                dst = out_dir / bres["wheel"]["name"]
                dst.write_bytes(raw)
                res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
                (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")

        sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
