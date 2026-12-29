#!/usr/bin/env python3
"""Phase 2B: build PR #290/#294/#297 exact commits on worker-0 and refresh peer NFS caches."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_NAME = "ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261229_155616_{JOB_NAME}"
REPOS_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos"
BARE_REPO_REMOTE = f"{REPOS_DIR}/tilexr-verify-20261229.git"
VERIFY_ROOT = f"{REPOS_DIR}/verify-20261229"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
LOG_DIR = f"{RUN_DIR}/nodes/worker-0/logs"

JOB_TEXT = """作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

REMOTE_BUILD_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export TILEXR_SOC_NAME=ascend950
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
export ASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}"
if [ ! -r "${ASCEND_DRIVER_PATH}/kernel/inc" ] && [ -d "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" ]; then
  mkdir -p "${SHIM_DIR}/kernel" "${SHIM_DIR}/lib64"
  ln -sfn "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" "${SHIM_DIR}/kernel/inc"
  ln -sfn "${ASCEND_DRIVER_PATH}/lib64/driver" "${SHIM_DIR}/lib64/driver"
  if [ -d "${ASCEND_DRIVER_PATH}/lib64/common" ]; then
    ln -sfn "${ASCEND_DRIVER_PATH}/lib64/common" "${SHIM_DIR}/lib64/common"
  fi
  export ASCEND_DRIVER_PATH="${SHIM_DIR}"
fi
cmake -S "${SRC_DIR}" -B "${BDIR}" -GNinja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${STAGE_INSTALL}" -DCMAKE_INSTALL_LIBDIR=lib \
  -DTILEXR_DIAGNOSTICS_SOC_TYPE=ascend950 \
  -DTILEXR_COLLECTIVES_SOC_TYPE=ascend950 \
  -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_TESTS=ON \
  -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
  -DTILEXR_COLLECTIVES_ENABLE_PROFILING="${PROF_FLAG}" \
  -DASCEND_HOME_PATH="${ASCEND_HOME_PATH}" -DASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH}"
cmake --build "${BDIR}" -j 64
cmake --install "${BDIR}"
mkdir -p "${STAGE_INSTALL}/bin"
if [ -x "${BDIR}/tests/collectives/tilexr_collective_perf" ]; then
  cp -f "${BDIR}/tests/collectives/tilexr_collective_perf" "${STAGE_INSTALL}/bin/tilexr_collective_perf"
else
  echo "MISSING_BIN=tilexr_collective_perf" >&2
  exit 2
fi
for req in \
  "${STAGE_INSTALL}/lib/libtile-comm.so" \
  "${STAGE_INSTALL}/lib/libtilexr-diagnostics.so" \
  "${STAGE_INSTALL}/lib/libtilexr-collectives.so" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel_128.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_diagnostics_op.o" \
  "${STAGE_INSTALL}/bin/tilexr_collective_perf"; do
  test -f "${req}" || { echo "MISSING_ARTIFACT=${req}" >&2; exit 3; }
done
"""

REMOTE_HARNESS_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
g++ -std=c++17 -O2 \
  -I"${STAGE_INSTALL}/include" \
  -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
  "${HARNESS_SRC}" \
  -L"${STAGE_INSTALL}/lib" \
  -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
  -Wl,-rpath,"${FINAL_INSTALL}/lib" \
  -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lruntime -pthread \
  -o "${STAGE_INSTALL}/bin/a5_clock_multi"
"""

REMOTE_PY = r"""import concurrent.futures, os, shutil, subprocess, time

bare_repo = CFG["bare_repo"]
build_root = CFG["build_root"]
log_dir = CFG["log_dir"]
verify_root = CFG["verify_root"]
shim_dir = CFG["shim_dir"]
harness_src = CFG["harness_src"]
job_name = CFG["job_name"]
build_sh = CFG["build_sh"]
harness_sh = CFG["harness_sh"]
prof_py_src = CFG["prof_py_src"]
targets = CFG["targets"]

os.makedirs(build_root, exist_ok=True)
os.makedirs(log_dir, exist_ok=True)
os.makedirs(verify_root, exist_ok=True)

# Copy profiling python tools atomically
prof_py_dst = os.path.join(verify_root, "profiling-py")
prof_py_tmp = prof_py_dst + ".tmp"
prof_py_old = prof_py_dst + ".old"
if os.path.isdir(prof_py_src):
    for p in (prof_py_tmp, prof_py_old):
        if os.path.exists(p):
            shutil.rmtree(p)
    shutil.copytree(prof_py_src, prof_py_tmp)
    if os.path.exists(prof_py_dst):
        os.rename(prof_py_dst, prof_py_old)
    os.rename(prof_py_tmp, prof_py_dst)
    if os.path.exists(prof_py_old):
        shutil.rmtree(prof_py_old)

results = {}
all_ok = True
checked_srcs = {}
for item in targets:
    tag = item["tag"]
    sha = item["sha"]
    prof_flag = item["prof_flag"]
    src_key = sha[:12]
    src_dir = os.path.join(build_root, "src-" + src_key)
    if src_key not in checked_srcs:
        if os.path.exists(src_dir):
            shutil.rmtree(src_dir)
        subprocess.run(["git", "clone", "--shared", "--no-checkout", bare_repo, src_dir], check=True)
        subprocess.run(["git", "-C", src_dir, "checkout", "--detach", sha], check=True)
        head = subprocess.check_output(["git", "-C", src_dir, "rev-parse", "HEAD"], text=True).strip()
        if head != sha:
            raise RuntimeError("HEAD mismatch for " + tag + ": " + head + " != " + sha)
        checked_srcs[src_key] = src_dir

    t0 = time.monotonic()
    bdir = os.path.join(build_root, "build-" + tag)
    stage_install = os.path.join(build_root, "install-" + tag)
    final_dir = os.path.join(verify_root, tag)
    final_install = os.path.join(final_dir, "install")
    final_tmp = final_install + ".tmp"
    final_old = final_install + ".old"
    log_path = os.path.join(log_dir, "build_" + tag + ".log")
    for p in (bdir, stage_install):
        if os.path.exists(p):
            shutil.rmtree(p)
    os.makedirs(final_dir, exist_ok=True)

    env = dict(os.environ)
    env.update({
        "SRC_DIR": src_dir,
        "BDIR": bdir,
        "STAGE_INSTALL": stage_install,
        "FINAL_INSTALL": final_install,
        "SHIM_DIR": shim_dir,
        "PROF_FLAG": prof_flag,
        "HARNESS_SRC": harness_src,
    })
    with open(log_path, "w", encoding="utf-8") as lf:
        proc = subprocess.run(["bash", "-lc", build_sh], env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=240)
    if proc.returncode != 0:
        with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
            tail = lf.read().splitlines()[-15:]
        results[tag] = {"ok": False, "sha": sha, "rc": proc.returncode, "elapsed_s": round(time.monotonic() - t0, 2), "log_tail": tail}
        all_ok = False
        break

    harness_ok = False
    harness_err = ""
    if os.path.isfile(harness_src):
        hp = subprocess.run(["bash", "-lc", harness_sh], env=env, capture_output=True, text=True, timeout=60)
        harness_ok = (hp.returncode == 0)
        if not harness_ok:
            harness_err = (hp.stderr or hp.stdout).strip()[-240:]

    # Atomic swap into shared NFS
    for p in (final_tmp, final_old):
        if os.path.exists(p):
            shutil.rmtree(p)
    shutil.copytree(stage_install, final_tmp, symlinks=True)
    if os.path.exists(final_install):
        os.rename(final_install, final_old)
    os.rename(final_tmp, final_install)
    if os.path.exists(final_old):
        shutil.rmtree(final_old)

    results[tag] = {
        "ok": True,
        "sha": sha,
        "rc": 0,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "install": final_install,
        "a5_clock_multi_ok": harness_ok,
        "a5_clock_multi_err": harness_err,
    }

refreshed = 0
if all_ok:
    peers = [job_name + "-worker-" + str(i) + "." + job_name for i in range(1, 16)]
    def touch(host):
        p = subprocess.run(
            ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "root@" + host, "ls '" + verify_root + "' >/dev/null 2>&1 || true"],
            capture_output=True,
            timeout=15,
        )
        return p.returncode == 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        refreshed = sum(1 for ok in ex.map(touch, peers) if ok)

print("__MA_JSON__" + json.dumps({
    "ok": all_ok,
    "profiling_py_ready": os.path.isdir(prof_py_dst),
    "nfs_refreshed_peers": refreshed,
    "builds": results,
}, ensure_ascii=False))
"""


def _clean(value: object, limit: int = 300, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrubs: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrubs.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrubs:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()[:limit]


def _find_key(key_name: str) -> Path | None:
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    up = os.environ.get("USERPROFILE")
    if up:
        alt = Path(up) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)
    found = modelarts_workers.find_private_key(key_name, search_dirs)
    if found is not None:
        return found
    if not EXTRA_KEY_DIR.is_dir():
        return None
    files = [p for p in sorted(EXTRA_KEY_DIR.iterdir()) if p.is_file() and not p.name.lower().endswith(".pub")]
    pems = [p for p in files if p.name.lower().endswith(".pem")]
    for p in files:
        ln = p.name.lower()
        if "huabei3" in ln and "fp8" in ln:
            return p
    for p in files:
        if "huabei3" in p.name.lower():
            return p
    if len(pems) == 1:
        return pems[0]
    return None


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def main() -> int:
    t0 = time.monotonic()
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    cfg = {
        "bare_repo": BARE_REPO_REMOTE,
        "build_root": LOCAL_TMP_ROOT + "/build",
        "log_dir": LOG_DIR,
        "verify_root": VERIFY_ROOT,
        "shim_dir": LOCAL_TMP_ROOT + "/driver-shim",
        "harness_src": REPOS_DIR + "/a5_clock_multi.cpp",
        "job_name": JOB_NAME,
        "build_sh": REMOTE_BUILD_SH,
        "harness_sh": REMOTE_HARNESS_SH,
        "prof_py_src": LOCAL_TMP_ROOT + "/build/pr289-src/tools/profiling/python",
        "targets": [
            {"tag": "pr290-off", "sha": "fd946429e7aac143933b5fb29827b528667ddc5c", "prof_flag": "OFF"},
            {"tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "prof_flag": "OFF"},
            {"tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "prof_flag": "OFF"},
            {"tag": "pr297-on", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "prof_flag": "ON"},
        ],
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + REMOTE_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=510)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "build_290_294_297", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    res["elapsed_s"] = round(time.monotonic() - t0, 2)
    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
