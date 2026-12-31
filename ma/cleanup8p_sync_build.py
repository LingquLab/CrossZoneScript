#!/usr/bin/env python3
"""Phase 1: check occupancy across 16 workers, sync 3de025ca, build OFF/ON and check_status_8p."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_ID = "438bc214-cfc9-4924-9c12-4203719058b2"
JOB_NAME = f"ma-job-{JOB_ID}"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261231_143900_{JOB_NAME}"
REPOS_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos"
BARE_REPO_REMOTE = f"{REPOS_DIR}/tilexr-cleanup8p-20261231.git"
VERIFY_ROOT = f"{REPOS_DIR}/verify-20261231"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
LOG_DIR = f"{RUN_DIR}/nodes/worker-0/logs"
REPO_URL = "https://github.com/LingquLab/TileXR.git"
TARGET_BRANCH = "refactor/cleanup-8p-alltoall"
TARGET_SHA = "3de025ca2d9454b179f4e063d1998d1560c454bd"

JOB_TEXT = """作业ID
438bc214-cfc9-4924-9c12-4203719058b2
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31837
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CHECK_STATUS_CPP = r"""#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

#include "acl/acl.h"
#include <tilexr/collectives.h>
#include <tilexr/comm/api.h>

namespace {

int32_t PatternVal(int src, int dst, int64_t i)
{
    return static_cast<int32_t>(((src * 8 + dst) * 100003 + i) & 0x7FFFFFFF);
}

bool Fail(int rank, const char *msg, int actual, int expected)
{
    std::cerr << "[rank " << rank << "] FAIL " << msg
              << " actual=" << actual << " expected=" << expected << std::endl;
    return false;
}

bool VerifyRecv(int rank, int64_t count, const std::vector<int32_t> &hostRecv)
{
    for (int src = 0; src < 8; ++src) {
        for (int64_t i = 0; i < count; ++i) {
            const int32_t got = hostRecv[static_cast<size_t>(src * count + i)];
            const int32_t exp = PatternVal(src, rank, i);
            if (got != exp) {
                std::cerr << "[rank " << rank << "] DATA mismatch src=" << src
                          << " i=" << i << " got=" << got << " exp=" << exp << std::endl;
                return false;
            }
        }
    }
    return true;
}

} // namespace

int main(int argc, char **argv)
{
    int rank = -1;
    int devId = -1;
    for (int i = 1; i + 1 < argc; i += 2) {
        std::string k = argv[i];
        if (k == "--rank") rank = std::atoi(argv[i + 1]);
        else if (k == "--device-id") devId = std::atoi(argv[i + 1]);
    }
    if (rank < 0 || rank >= 8) {
        std::cerr << "invalid --rank" << std::endl;
        return 2;
    }
    if (devId < 0) devId = rank;

    constexpr int64_t kCount = 4096;
    constexpr int64_t kTotal = kCount * 8;
    const size_t kBytes = static_cast<size_t>(kTotal) * sizeof(int32_t);

    if (aclInit(nullptr) != ACL_SUCCESS || aclrtSetDevice(devId) != ACL_SUCCESS) {
        std::cerr << "[rank " << rank << "] acl init/setDevice failed" << std::endl;
        return 1;
    }

    aclrtStream stream = nullptr;
    aclrtStream otherStream = nullptr;
    TileXRCommPtr comm = nullptr;
    int32_t *devSend = nullptr;
    int32_t *devRecv = nullptr;
    bool ok = true;

    if (aclrtCreateStream(&stream) != ACL_SUCCESS ||
        aclrtCreateStream(&otherStream) != ACL_SUCCESS ||
        aclrtMalloc(reinterpret_cast<void **>(&devSend), kBytes, ACL_MEM_MALLOC_HUGE_FIRST) != ACL_SUCCESS ||
        aclrtMalloc(reinterpret_cast<void **>(&devRecv), kBytes, ACL_MEM_MALLOC_HUGE_FIRST) != ACL_SUCCESS) {
        std::cerr << "[rank " << rank << "] stream/malloc failed" << std::endl;
        ok = false;
    }

    std::vector<int32_t> hostSend(static_cast<size_t>(kTotal), 0);
    std::vector<int32_t> hostRecv(static_cast<size_t>(kTotal), -1);
    for (int dst = 0; dst < 8; ++dst) {
        for (int64_t i = 0; i < kCount; ++i) {
            hostSend[static_cast<size_t>(dst * kCount + i)] = PatternVal(rank, dst, i);
        }
    }
    if (ok && (aclrtMemcpy(devSend, kBytes, hostSend.data(), kBytes, ACL_MEMCPY_HOST_TO_DEVICE) != ACL_SUCCESS ||
               aclrtMemset(devRecv, kBytes, 0xFF, kBytes) != ACL_SUCCESS)) {
        std::cerr << "[rank " << rank << "] H2D/memset failed" << std::endl;
        ok = false;
    }
    if (ok) {
        int rc = TileXRCommInitRankWithSharedQpDomain(0, 8, rank, &comm);
        if (rc != TileXR::TILEXR_SUCCESS || comm == nullptr) {
            ok = Fail(rank, "TileXRCommInitRankWithSharedQpDomain", rc, TileXR::TILEXR_SUCCESS);
        }
    }

    if (ok) {
        TileXRAllToAllStatus st {};
        TileXRCollectiveOptions optAiv { TILEXR_COLLECTIVE_BACKEND_AIV };
        TileXRCollectiveOptions optUdma { TILEXR_COLLECTIVE_BACKEND_UDMA };

        int rc = TileXRAllToAllCheckStatus(comm, stream, &st);
        if (rc != TileXR::TILEXR_ERROR_NOT_SUPPORT)
            ok = Fail(rank, "pre-launch CheckStatus", rc, TileXR::TILEXR_ERROR_NOT_SUPPORT);

        if (ok) {
            rc = TileXRAllToAllEx(devSend, devRecv, kCount, TileXR::TILEXR_DATA_TYPE_INT32, comm, stream, &optAiv);
            if (rc != TileXR::TILEXR_ERROR_NOT_SUPPORT)
                ok = Fail(rank, "explicit8 reject AIV", rc, TileXR::TILEXR_ERROR_NOT_SUPPORT);
        }
        if (ok) {
            rc = TileXRAllToAllEx(devSend, devSend + 16, kCount, TileXR::TILEXR_DATA_TYPE_INT32, comm, stream, &optUdma);
            if (rc != TileXR::TILEXR_ERROR_PARA_CHECK_FAIL)
                ok = Fail(rank, "explicit8 reject overlap", rc, TileXR::TILEXR_ERROR_PARA_CHECK_FAIL);
        }
        if (ok) {
            rc = TileXRAllToAllEx(devSend, devRecv, kCount, TileXR::TILEXR_DATA_TYPE_INT32, comm, stream, &optUdma);
            if (rc != TileXR::TILEXR_SUCCESS)
                ok = Fail(rank, "first explicit8 launch", rc, TileXR::TILEXR_SUCCESS);
        }
        if (ok) {
            rc = TileXRAllToAllCheckStatus(comm, otherStream, &st);
            if (rc != TileXR::TILEXR_ERROR_PARA_CHECK_FAIL)
                ok = Fail(rank, "CheckStatus wrong stream", rc, TileXR::TILEXR_ERROR_PARA_CHECK_FAIL);
        }
        if (ok) {
            rc = TileXRAllToAllCheckStatus(comm, stream, &st);
            if (rc != TileXR::TILEXR_SUCCESS || st.code != 0U)
                ok = Fail(rank, "CheckStatus after launch1", rc, TileXR::TILEXR_SUCCESS);
        }
        if (ok) {
            if (aclrtMemcpy(hostRecv.data(), kBytes, devRecv, kBytes, ACL_MEMCPY_DEVICE_TO_HOST) != ACL_SUCCESS ||
                !VerifyRecv(rank, kCount, hostRecv)) {
                ok = false;
            }
        }
        if (ok) {
            rc = TileXRAllToAllEx(devSend, devRecv, kCount / 2, TileXR::TILEXR_DATA_TYPE_INT32, comm, stream, nullptr);
            if (rc != TileXR::TILEXR_ERROR_PARA_CHECK_FAIL)
                ok = Fail(rank, "explicit8 reject count change", rc, TileXR::TILEXR_ERROR_PARA_CHECK_FAIL);
        }
        if (ok) {
            std::fill(hostRecv.begin(), hostRecv.end(), -1);
            if (aclrtMemset(devRecv, kBytes, 0xFF, kBytes) != ACL_SUCCESS) ok = false;
        }
        if (ok) {
            rc = TileXRAllToAllEx(devSend, devRecv, kCount, TileXR::TILEXR_DATA_TYPE_INT32, comm, stream, nullptr);
            if (rc != TileXR::TILEXR_SUCCESS)
                ok = Fail(rank, "steady explicit8 launch", rc, TileXR::TILEXR_SUCCESS);
        }
        if (ok) {
            rc = TileXRAllToAllCheckStatus(comm, stream, &st);
            if (rc != TileXR::TILEXR_SUCCESS || st.code != 0U)
                ok = Fail(rank, "CheckStatus after launch2", rc, TileXR::TILEXR_SUCCESS);
        }
        if (ok) {
            if (aclrtMemcpy(hostRecv.data(), kBytes, devRecv, kBytes, ACL_MEMCPY_DEVICE_TO_HOST) != ACL_SUCCESS ||
                !VerifyRecv(rank, kCount, hostRecv)) {
                ok = false;
            }
        }
    }

    if (comm != nullptr) (void)TileXRCommDestroy(comm);
    if (devSend != nullptr) (void)aclrtFree(devSend);
    if (devRecv != nullptr) (void)aclrtFree(devRecv);
    if (otherStream != nullptr) (void)aclrtDestroyStream(otherStream);
    if (stream != nullptr) (void)aclrtDestroyStream(stream);
    (void)aclrtResetDevice(devId);
    (void)aclFinalize();
    if (ok) {
        std::cout << "[rank " << rank << "] CHECK_STATUS_8P_OK" << std::endl;
    }
    return ok ? 0 : 1;
}
"""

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
for bin_name in tilexr_collective_perf test_tilexr_collectives_correctness; do
  if [ -x "${BDIR}/tests/collectives/${bin_name}" ]; then
    cp -f "${BDIR}/tests/collectives/${bin_name}" "${STAGE_INSTALL}/bin/${bin_name}"
  else
    echo "MISSING_BIN=${bin_name}" >&2
    exit 2
  fi
done
if [ "${PROF_FLAG}" = "OFF" ] && [ -n "${CHECK_STATUS_SRC:-}" ]; then
  g++ -std=c++14 -O2 -Wall -Wextra \
    -I"${STAGE_INSTALL}/include" \
    -I"${SRC_DIR}/include" \
    -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
    "${CHECK_STATUS_SRC}" \
    -L"${STAGE_INSTALL}/lib" \
    -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
    -Wl,-rpath,'$ORIGIN/../lib' \
    -ltilexr-collectives -ltile-comm -lascendcl \
    -o "${STAGE_INSTALL}/bin/check_status_8p"
fi
for req in \
  "${STAGE_INSTALL}/lib/libtile-comm.so" \
  "${STAGE_INSTALL}/lib/libtilexr-collectives.so" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_fullmesh_a5_kernel.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o" \
  "${STAGE_INSTALL}/bin/tilexr_collective_perf"; do
  test -f "${req}" || { echo "MISSING_ARTIFACT=${req}" >&2; exit 3; }
done
if [ "${PROF_FLAG}" = "OFF" ]; then
  test -x "${STAGE_INSTALL}/bin/check_status_8p" || { echo "MISSING_ARTIFACT=check_status_8p" >&2; exit 3; }
fi
rm -rf "${FINAL_TMP}" "${FINAL_INSTALL}.old"
cp -a "${STAGE_INSTALL}" "${FINAL_TMP}"
if [ -d "${FINAL_INSTALL}" ]; then mv "${FINAL_INSTALL}" "${FINAL_INSTALL}.old"; fi
mv "${FINAL_TMP}" "${FINAL_INSTALL}"
rm -rf "${FINAL_INSTALL}.old"
"""

REMOTE_BUILD_PY = r"""import os, shutil, subprocess, time

bare_repo = CFG["bare_repo"]
src_dir = CFG["src_dir"]
build_root = CFG["build_root"]
log_dir = CFG["log_dir"]
verify_root = CFG["verify_root"]
sha = CFG["sha"]
shim_dir = CFG["shim_dir"]
build_sh = CFG["build_sh"]
check_src_text = CFG["check_status_cpp"]

os.makedirs(build_root, exist_ok=True)
os.makedirs(log_dir, exist_ok=True)
os.makedirs(verify_root, exist_ok=True)

check_src = os.path.join(build_root, "check_status_8p.cpp")
with open(check_src, "w", encoding="utf-8") as cf:
    cf.write(check_src_text)

if os.path.exists(src_dir):
    shutil.rmtree(src_dir)
subprocess.run(["git", "clone", "--shared", "--no-checkout", bare_repo, src_dir], check=True)
subprocess.run(["git", "-C", src_dir, "checkout", "--detach", sha], check=True)
head = subprocess.check_output(["git", "-C", src_dir, "rev-parse", "HEAD"], text=True).strip()
if head != sha:
    raise RuntimeError("HEAD mismatch: " + head + " != " + sha)

results = {}
for mode, prof_flag in (("off", "OFF"), ("on", "ON")):
    t0 = time.monotonic()
    bdir = os.path.join(build_root, "cleanup8p-build-" + mode)
    stage_install = os.path.join(build_root, "cleanup8p-install-" + mode)
    final_dir = os.path.join(verify_root, "cleanup8p-" + mode)
    final_install = os.path.join(final_dir, "install")
    final_tmp = final_install + ".tmp"
    log_path = os.path.join(log_dir, "build_cleanup8p_" + mode + ".log")
    if os.path.exists(bdir):
        shutil.rmtree(bdir)
    if os.path.exists(stage_install):
        shutil.rmtree(stage_install)
    os.makedirs(final_dir, exist_ok=True)

    env = dict(os.environ)
    env.update({
        "SRC_DIR": src_dir,
        "BDIR": bdir,
        "STAGE_INSTALL": stage_install,
        "FINAL_INSTALL": final_install,
        "FINAL_TMP": final_tmp,
        "SHIM_DIR": shim_dir,
        "PROF_FLAG": prof_flag,
        "CHECK_STATUS_SRC": check_src,
    })
    with open(log_path, "w", encoding="utf-8") as lf:
        proc = subprocess.run(["bash", "-lc", build_sh], env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=240)
    elapsed = round(time.monotonic() - t0, 2)
    if proc.returncode != 0:
        with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
            tail = lf.read().splitlines()[-20:]
        results[mode] = {"ok": False, "rc": proc.returncode, "elapsed_s": elapsed, "log_tail": tail}
        print("__MA_JSON__" + json.dumps({"ok": False, "head": head, "builds": results}, ensure_ascii=False))
        raise SystemExit(0)
    results[mode] = {"ok": True, "rc": 0, "elapsed_s": elapsed, "install": final_install, "log": log_path}

print("__MA_JSON__" + json.dumps({"ok": True, "head": head, "builds": results}, ensure_ascii=False))
"""

OCC_PY = r"""import concurrent.futures, json, subprocess

job_name = CFG["job_name"]

def parse_npu_busy(text):
    in_proc = False
    cnt = 0
    for raw in text.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            toks = line.strip("|").split()
            if len(toks) >= 3 and any(t.isdigit() for t in toks[:2]):
                cnt += 1
    return cnt

def check_one(idx):
    name = "worker-" + str(idx)
    if idx == 0:
        p = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=20)
    else:
        host = job_name + "-worker-" + str(idx) + "." + job_name
        p = subprocess.run(
            ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
             "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "root@" + host, "npu-smi info"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    if p.returncode != 0:
        return idx, name, -1
    return idx, name, parse_npu_busy(p.stdout)

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    rows = list(ex.map(check_one, range(16)))
occ = {name: cnt for _, name, cnt in sorted(rows)}
idle = [name for _, name, cnt in sorted(rows) if cnt == 0]
print("__MA_JSON__" + json.dumps({"ok": True, "occupancy": occ, "idle_workers": idle}, ensure_ascii=False))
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


def _emit_ok(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def _remote_bare_repo_matches(entry: dict, key_file: Path) -> bool:
    check_py = (
        "import json, os, subprocess\n"
        f"repo = {BARE_REPO_REMOTE!r}\n"
        "val = ''\n"
        "if os.path.isdir(repo):\n"
        "    p = subprocess.run(['git', '-C', repo, 'rev-parse', 'refs/heads/cleanup8p'], capture_output=True, text=True)\n"
        "    if p.returncode == 0:\n"
        "        val = p.stdout.strip()\n"
        f"print('__MA_JSON__' + json.dumps({{'ok': val == {TARGET_SHA!r}, 'actual': val}}))\n"
    )
    res = modelarts_workers.run_entry_python(entry, key_file, check_py, timeout=30)
    return bool(res.get("ok"))


def _sync_bare_repo(entry: dict, key_file: Path) -> tuple[int, bool]:
    if _remote_bare_repo_matches(entry, key_file):
        return 0, True

    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git not found on green")
    bare_dir = Path.cwd() / ".tilexr-cleanup8p.git"
    if not (bare_dir / "HEAD").is_file():
        bare_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([git_bin, "init", "--bare", str(bare_dir)], check=True, capture_output=True, text=True, timeout=30)

    subprocess.run(
        [git_bin, "-C", str(bare_dir), "fetch", "--depth=1", "--force", REPO_URL,
         f"+refs/heads/{TARGET_BRANCH}:refs/heads/cleanup8p"],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    actual = subprocess.check_output(
        [git_bin, "-C", str(bare_dir), "rev-parse", "refs/heads/cleanup8p"],
        text=True,
        timeout=15,
    ).strip()
    if actual != TARGET_SHA:
        raise RuntimeError(f"SHA mismatch for {TARGET_BRANCH}: expected {TARGET_SHA}, got {actual}")

    ssh_bin = modelarts_workers.find_openssh_tool("ssh") or "ssh"
    with tempfile.TemporaryDirectory(prefix="txr-c8p-") as td:
        archive = Path(td) / "tilexr-cleanup8p.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(bare_dir, arcname="tilexr-cleanup8p-20261231.git")
        archive_bytes = archive.stat().st_size

        tmp_dest = f"{BARE_REPO_REMOTE}.tmp.{os.getpid()}"
        unpack_cmd = (
            f"set -eu; mkdir -p {REPOS_DIR}; rm -rf {tmp_dest}; mkdir -p {tmp_dest}; "
            f"tar -xzf - -C {tmp_dest} --strip-components=1; "
            f'test "$(git -C {tmp_dest} rev-parse refs/heads/cleanup8p)" = "{TARGET_SHA}"; '
            f"rm -rf {BARE_REPO_REMOTE}.old; "
            f"if [ -d {BARE_REPO_REMOTE} ]; then mv {BARE_REPO_REMOTE} {BARE_REPO_REMOTE}.old; fi; "
            f"mv {tmp_dest} {BARE_REPO_REMOTE}; rm -rf {BARE_REPO_REMOTE}.old; "
            "echo __MA_REPO_OK__"
        )
        with open(archive, "rb") as fin:
            proc = subprocess.run(
                [ssh_bin, *modelarts_workers.entry_ssh_base_opts(key_file, entry["port"]),
                 f"{entry['user']}@{entry['host']}", unpack_cmd],
                stdin=fin,
                capture_output=True,
                timeout=180,
            )
        if proc.returncode != 0 or b"__MA_REPO_OK__" not in proc.stdout:
            err_tail = _clean(proc.stderr.decode("utf-8", errors="replace")[-300:], 300, key_file)
            raise RuntimeError(f"bare repo upload failed rc={proc.returncode}: {err_tail}")
    return archive_bytes, False


def main() -> int:
    started = time.monotonic()
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    try:
        occ_script = f"import json\nCFG = json.loads({json.dumps(json.dumps({'job_name': JOB_NAME}))})\n" + OCC_PY
        ores = modelarts_workers.run_entry_python(parsed["entry"], key_file, occ_script, timeout=60)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "occupancy", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    try:
        archive_bytes, sync_reused = _sync_bare_repo(parsed["entry"], key_file)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "git_sync", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    cfg = {
        "bare_repo": BARE_REPO_REMOTE,
        "src_dir": LOCAL_TMP_ROOT + "/build/cleanup8p-src",
        "build_root": LOCAL_TMP_ROOT + "/build",
        "log_dir": LOG_DIR,
        "verify_root": VERIFY_ROOT,
        "sha": TARGET_SHA,
        "shim_dir": LOCAL_TMP_ROOT + "/driver-shim",
        "build_sh": REMOTE_BUILD_SH,
        "check_status_cpp": CHECK_STATUS_CPP,
    }
    build_script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + REMOTE_BUILD_PY
    try:
        bres = modelarts_workers.run_entry_python(parsed["entry"], key_file, build_script, timeout=400)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "build_cleanup8p", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    builds = bres.get("builds") or {}
    payload = {
        "ok": bool(bres.get("ok")),
        "elapsed_s": round(time.monotonic() - started, 2),
        "job_id": JOB_ID,
        "git_sync_reused": sync_reused,
        "git_archive_bytes": archive_bytes,
        "head": bres.get("head"),
        "builds": builds,
        "occupancy": ores.get("occupancy"),
        "idle_workers": ores.get("idle_workers"),
    }
    if not payload["ok"]:
        return _emit_err(payload)
    return _emit_ok(payload)


if __name__ == "__main__":
    raise SystemExit(main())
