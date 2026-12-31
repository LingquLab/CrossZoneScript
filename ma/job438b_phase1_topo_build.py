#!/usr/bin/env python3
"""Phase 1 on job 438bc214: 16-worker topology/occupancy probe, sync 3de025ca, build OFF/ON + check_status_8p + bench_alltoall_16p."""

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
PR290_INSTALL = f"{REPOS_DIR}/verify-20261229/pr290-off/install"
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

CHECK_STATUS_CPP = r"""#include <algorithm>
#include <cstdint>
#include <cstdlib>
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

BENCH_16P_CPP = r"""#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

#include "acl/acl.h"
#include <tilexr/collectives.h>
#include <tilexr/comm/api.h>

namespace {

inline uint32_t MixPattern(uint32_t src, uint32_t dst, uint64_t i)
{
    return (src << 28) | (dst << 24) | ((static_cast<uint32_t>(i) ^ static_cast<uint32_t>(i >> 24)) & 0x00FFFFFFU);
}

} // namespace

int main(int argc, char **argv)
{
    int rank = -1;
    int rankSize = 16;
    int devId = -1;
    uint64_t bytes = 1073741824ULL;
    int warmup = 5;
    int iters = 20;
    int check = 1;

    for (int i = 1; i + 1 < argc; i += 2) {
        std::string k = argv[i];
        std::string v = argv[i + 1];
        if (k == "--rank") rank = std::atoi(v.c_str());
        else if (k == "--rank-size") rankSize = std::atoi(v.c_str());
        else if (k == "--device-id") devId = std::atoi(v.c_str());
        else if (k == "--bytes") bytes = std::strtoull(v.c_str(), nullptr, 10);
        else if (k == "--warmup") warmup = std::atoi(v.c_str());
        else if (k == "--iters") iters = std::atoi(v.c_str());
        else if (k == "--check") check = std::atoi(v.c_str());
    }
    if (rank < 0 || rank >= rankSize || rankSize <= 0 || rankSize > 16 || iters <= 0 || warmup < 0 ||
        bytes == 0ULL || (bytes % (static_cast<uint64_t>(rankSize) * 4ULL)) != 0ULL) {
        std::cerr << "invalid args" << std::endl;
        return 2;
    }
    if (devId < 0) devId = rank % 8;

    const uint64_t totalElems = bytes / sizeof(uint32_t);
    const uint64_t countPerPeer = totalElems / static_cast<uint64_t>(rankSize);
    const size_t bufBytes = static_cast<size_t>(bytes);

    if (aclInit(nullptr) != ACL_SUCCESS || aclrtSetDevice(devId) != ACL_SUCCESS) {
        std::cerr << "[rank " << rank << "] acl init/setDevice failed" << std::endl;
        return 1;
    }

    aclrtStream stream = nullptr;
    TileXRCommPtr comm = nullptr;
    uint32_t *devSend = nullptr;
    uint32_t *devRecv = nullptr;
    bool ok = true;

    if (aclrtCreateStream(&stream) != ACL_SUCCESS ||
        aclrtMalloc(reinterpret_cast<void **>(&devSend), bufBytes, ACL_MEM_MALLOC_HUGE_FIRST) != ACL_SUCCESS ||
        aclrtMalloc(reinterpret_cast<void **>(&devRecv), bufBytes, ACL_MEM_MALLOC_HUGE_FIRST) != ACL_SUCCESS) {
        std::cerr << "[rank " << rank << "] stream/malloc failed bytes=" << bytes << std::endl;
        ok = false;
    }

    if (ok) {
        std::vector<uint32_t> hostSend;
        if (check != 0) {
            hostSend.resize(static_cast<size_t>(totalElems));
            const uint32_t src = static_cast<uint32_t>(rank);
            for (int dst = 0; dst < rankSize; ++dst) {
                uint32_t *base = hostSend.data() + static_cast<uint64_t>(dst) * countPerPeer;
                const uint32_t d = static_cast<uint32_t>(dst);
                for (uint64_t i = 0; i < countPerPeer; ++i) {
                    base[i] = MixPattern(src, d, i);
                }
            }
            if (aclrtMemcpy(devSend, bufBytes, hostSend.data(), bufBytes, ACL_MEMCPY_HOST_TO_DEVICE) != ACL_SUCCESS ||
                aclrtMemset(devRecv, bufBytes, 0xFF, bufBytes) != ACL_SUCCESS) {
                std::cerr << "[rank " << rank << "] H2D/memset failed" << std::endl;
                ok = false;
            }
        } else {
            if (aclrtMemset(devSend, bufBytes, rank + 1, bufBytes) != ACL_SUCCESS ||
                aclrtMemset(devRecv, bufBytes, 0, bufBytes) != ACL_SUCCESS) {
                std::cerr << "[rank " << rank << "] device memset failed" << std::endl;
                ok = false;
            }
        }
    }

    if (ok) {
        int rc = TileXRCommInitRankWithSharedQpDomain(0, rankSize, rank, &comm);
        if (rc != TileXR::TILEXR_SUCCESS || comm == nullptr) {
            std::cerr << "[rank " << rank << "] TileXRCommInitRankWithSharedQpDomain failed rc=" << rc << std::endl;
            ok = false;
        }
    }

    for (int i = 0; ok && i < warmup; ++i) {
        int rc = TileXRAllToAll(devSend, devRecv, static_cast<int64_t>(countPerPeer),
            TileXR::TILEXR_DATA_TYPE_INT32, comm, stream);
        if (rc != TileXR::TILEXR_SUCCESS) {
            std::cerr << "[rank " << rank << "] warmup TileXRAllToAll failed rc=" << rc << std::endl;
            ok = false;
        }
    }
    if (ok && aclrtSynchronizeStream(stream) != ACL_SUCCESS) {
        std::cerr << "[rank " << rank << "] warmup sync failed" << std::endl;
        ok = false;
    }

    std::vector<double> samples;
    samples.reserve(static_cast<size_t>(iters));
    for (int i = 0; ok && i < iters; ++i) {
        aclrtEvent s = nullptr;
        aclrtEvent e = nullptr;
        if (aclrtCreateEvent(&s) != ACL_SUCCESS ||
            aclrtCreateEvent(&e) != ACL_SUCCESS ||
            aclrtRecordEvent(s, stream) != ACL_SUCCESS) {
            std::cerr << "[rank " << rank << "] event start failed" << std::endl;
            ok = false;
        } else {
            int rc = TileXRAllToAll(devSend, devRecv, static_cast<int64_t>(countPerPeer),
                TileXR::TILEXR_DATA_TYPE_INT32, comm, stream);
            if (rc != TileXR::TILEXR_SUCCESS ||
                aclrtRecordEvent(e, stream) != ACL_SUCCESS ||
                aclrtSynchronizeEvent(e) != ACL_SUCCESS) {
                std::cerr << "[rank " << rank << "] iter " << i << " failed rc=" << rc << std::endl;
                ok = false;
            } else {
                float ms = 0.0f;
                if (aclrtEventElapsedTime(&ms, s, e) != ACL_SUCCESS) {
                    std::cerr << "[rank " << rank << "] elapsed failed" << std::endl;
                    ok = false;
                } else {
                    samples.push_back(static_cast<double>(ms) * 1000.0);
                }
            }
        }
        if (s != nullptr) (void)aclrtDestroyEvent(s);
        if (e != nullptr) (void)aclrtDestroyEvent(e);
    }

    uint64_t errors = 0ULL;
    if (ok && check != 0) {
        std::vector<uint32_t> hostRecv(static_cast<size_t>(totalElems), 0U);
        if (aclrtMemcpy(hostRecv.data(), bufBytes, devRecv, bufBytes, ACL_MEMCPY_DEVICE_TO_HOST) != ACL_SUCCESS) {
            std::cerr << "[rank " << rank << "] D2H failed" << std::endl;
            ok = false;
        } else {
            const uint32_t dst = static_cast<uint32_t>(rank);
            for (int src = 0; src < rankSize; ++src) {
                const uint32_t *base = hostRecv.data() + static_cast<uint64_t>(src) * countPerPeer;
                const uint32_t s = static_cast<uint32_t>(src);
                for (uint64_t i = 0; i < countPerPeer; ++i) {
                    if (base[i] != MixPattern(s, dst, i)) {
                        if (errors < 4ULL) {
                            std::cerr << "[rank " << rank << "] mismatch src=" << src
                                      << " i=" << i << " got=" << base[i]
                                      << " exp=" << MixPattern(s, dst, i) << std::endl;
                        }
                        ++errors;
                    }
                }
            }
            if (errors != 0ULL) ok = false;
        }
    }

    if (comm != nullptr) (void)TileXRCommDestroy(comm);
    if (devSend != nullptr) (void)aclrtFree(devSend);
    if (devRecv != nullptr) (void)aclrtFree(devRecv);
    if (stream != nullptr) (void)aclrtDestroyStream(stream);
    (void)aclrtResetDevice(devId);
    (void)aclFinalize();

    if (!samples.empty()) {
        double sum = 0.0;
        for (double x : samples) sum += x;
        const double avgUs = sum / static_cast<double>(samples.size());
        const auto mm = std::minmax_element(samples.begin(), samples.end());
        const double algBw = static_cast<double>(bytes) / avgUs / 1000.0;
        const double busBw = algBw * static_cast<double>(rankSize - 1) / static_cast<double>(rankSize);
        std::cout << std::fixed << std::setprecision(3)
                  << "BENCH_RES rank=" << rank
                  << " rs=" << rankSize
                  << " bytes=" << bytes
                  << " count=" << countPerPeer
                  << " iters=" << samples.size()
                  << " algbw=" << algBw
                  << " busbw=" << busBw
                  << " avg_us=" << avgUs
                  << " min_us=" << *mm.first
                  << " max_us=" << *mm.second
                  << " errors=" << errors
                  << std::endl;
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
if [ "${PROF_FLAG}" = "OFF" ]; then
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
  g++ -std=c++14 -O2 -Wall -Wextra \
    -I"${STAGE_INSTALL}/include" \
    -I"${SRC_DIR}/include" \
    -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
    "${BENCH_16P_SRC}" \
    -L"${STAGE_INSTALL}/lib" \
    -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
    -Wl,-rpath,'$ORIGIN/../lib' \
    -ltilexr-collectives -ltile-comm -lascendcl \
    -o "${STAGE_INSTALL}/bin/bench_alltoall_16p"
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
  test -x "${STAGE_INSTALL}/bin/bench_alltoall_16p" || { echo "MISSING_ARTIFACT=bench_alltoall_16p" >&2; exit 3; }
fi
rm -rf "${FINAL_TMP}" "${FINAL_INSTALL}.old"
cp -a "${STAGE_INSTALL}" "${FINAL_TMP}"
if [ -d "${FINAL_INSTALL}" ]; then mv "${FINAL_INSTALL}" "${FINAL_INSTALL}.old"; fi
mv "${FINAL_TMP}" "${FINAL_INSTALL}"
rm -rf "${FINAL_INSTALL}.old"
"""

PR290_BENCH_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
mkdir -p "${PR290_BENCH_DIR}"
g++ -std=c++14 -O2 -Wall -Wextra \
  -I"${PR290_INSTALL}/include" \
  -I"${SRC_DIR}/include" \
  -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
  "${BENCH_16P_SRC}" \
  -L"${PR290_INSTALL}/lib" \
  -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
  -Wl,-rpath,"${PR290_INSTALL}/lib" \
  -ltilexr-collectives -ltile-comm -lascendcl \
  -o "${PR290_BENCH_DIR}/bench_alltoall_16p.tmp"
mv -f "${PR290_BENCH_DIR}/bench_alltoall_16p.tmp" "${PR290_BENCH_DIR}/bench_alltoall_16p"
"""

REMOTE_BUILD_PY = r"""import os, shutil, subprocess, time

bare_repo = CFG["bare_repo"]
src_dir = CFG["src_dir"]
build_root = CFG["build_root"]
log_dir = CFG["log_dir"]
verify_root = CFG["verify_root"]
pr290_install = CFG["pr290_install"]
sha = CFG["sha"]
shim_dir = CFG["shim_dir"]
build_sh = CFG["build_sh"]
pr290_bench_sh = CFG["pr290_bench_sh"]

os.makedirs(build_root, exist_ok=True)
os.makedirs(log_dir, exist_ok=True)
os.makedirs(verify_root, exist_ok=True)

check_src = os.path.join(build_root, "check_status_8p.cpp")
with open(check_src, "w", encoding="utf-8") as cf:
    cf.write(CFG["check_status_cpp"])
bench_src = os.path.join(build_root, "bench_alltoall_16p.cpp")
with open(bench_src, "w", encoding="utf-8") as bf:
    bf.write(CFG["bench_16p_cpp"])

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
        "BENCH_16P_SRC": bench_src,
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

pr290_ready = os.path.isfile(os.path.join(pr290_install, "lib", "libtilexr-collectives.so")) and \
    os.path.isfile(os.path.join(pr290_install, "lib", "libtile-comm.so"))
pr290_bench_ok = False
pr290_bench_err = ""
if pr290_ready:
    pr290_bench_dir = os.path.join(verify_root, "pr290-bench")
    env = dict(os.environ)
    env.update({
        "PR290_INSTALL": pr290_install,
        "PR290_BENCH_DIR": pr290_bench_dir,
        "SRC_DIR": src_dir,
        "BENCH_16P_SRC": bench_src,
    })
    p = subprocess.run(["bash", "-lc", pr290_bench_sh], env=env, capture_output=True, text=True, timeout=60)
    pr290_bench_ok = (p.returncode == 0)
    if not pr290_bench_ok:
        pr290_bench_err = (p.stderr or p.stdout)[-300:]

print("__MA_JSON__" + json.dumps({
    "ok": True,
    "head": head,
    "builds": results,
    "pr290_ready": pr290_ready,
    "pr290_bench_ok": pr290_bench_ok,
    "pr290_bench_err": pr290_bench_err,
}, ensure_ascii=False))
"""

TOPO_OCC_PY = r"""import concurrent.futures, json, os, re, subprocess

job_name = CFG["job_name"]
pr290_install = CFG["pr290_install"]
repos_dir = CFG["repos_dir"]

probe_cmd = (
    "echo __IP__; hostname -I | awk '{print $1}'; "
    "echo __PODIP__; echo \"${MA_CURRENT_IP:-}\"; "
    "echo __SPOD__; timeout 8 npu-smi info -t spod-info -i 0 2>&1 || true; "
    "echo __NPUSMI__; timeout 8 npu-smi info 2>&1 || true"
)

def parse_npu(text):
    in_proc = False
    cnt = 0
    first_comm = ""
    for raw in text.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            if "No running processes" in line:
                continue
            toks = [t.strip() for t in line.strip("|").split("|")]
            if len(toks) >= 3 and re.search(r"\d", toks[0]) and toks[1].isdigit():
                cnt += 1
                if not first_comm:
                    first_comm = toks[2][:32]
    return cnt, first_comm

def parse_spod(text):
    out = {}
    for raw in text.splitlines():
        if ":" not in raw:
            continue
        k, v = raw.split(":", 1)
        k = k.strip()
        v = v.strip()
        if k in ("Super Pod Size", "Super Pod ID", "Chassis ID", "Server Index", "Super Pod Type"):
            out[k] = v
    return out

def check_one(idx):
    name = "worker-" + str(idx)
    try:
        if idx == 0:
            p = subprocess.run(["bash", "-lc", probe_cmd], capture_output=True, text=True, timeout=16)
        else:
            host = job_name + "-worker-" + str(idx) + "." + job_name
            p = subprocess.run(
                ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                 "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "-o", "LogLevel=ERROR", "root@" + host, probe_cmd],
                capture_output=True,
                text=True,
                timeout=16,
            )
    except subprocess.TimeoutExpired:
        return idx, {"name": name, "ok": False, "err": "timeout_16s", "npu_proc_count": -1}
    except Exception as exc:
        return idx, {"name": name, "ok": False, "err": type(exc).__name__ + ":" + str(exc)[:80], "npu_proc_count": -1}
    if p.returncode != 0:
        return idx, {"name": name, "ok": False, "rc": p.returncode, "err": (p.stderr or "")[-120:], "npu_proc_count": -1}
    sec = {}
    cur = "misc"
    for ln in p.stdout.splitlines():
        if ln in ("__IP__", "__PODIP__", "__SPOD__", "__NPUSMI__"):
            cur = ln.strip("_")
            sec[cur] = []
        else:
            sec.setdefault(cur, []).append(ln)
    ip_lines = [x.strip() for x in sec.get("IP", []) if x.strip()]
    ip = ip_lines[0].split()[0] if ip_lines else ""
    pod_lines = [x.strip() for x in sec.get("PODIP", []) if x.strip()]
    pod_ip = pod_lines[0].split()[0] if pod_lines else ""
    spod = parse_spod("\n".join(sec.get("SPOD", [])))
    cnt, comm = parse_npu("\n".join(sec.get("NPUSMI", [])))
    rec = {
        "name": name,
        "ok": True,
        "ip": ip,
        "pod_ip": pod_ip,
        "npu_proc_count": cnt,
        "super_pod_id": spod.get("Super Pod ID", ""),
        "chassis_id": spod.get("Chassis ID", ""),
        "server_index": spod.get("Server Index", ""),
        "super_pod_size": spod.get("Super Pod Size", ""),
        "super_pod_type": spod.get("Super Pod Type", ""),
    }
    if comm:
        rec["first_proc"] = comm
    return idx, rec

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    rows = list(ex.map(check_one, range(16)))
workers = [rec for _, rec in sorted(rows)]

a5_clock_bin = os.path.join(pr290_install, "bin", "a5_clock_multi")
a5_clock_cpp = os.path.join(repos_dir, "a5_clock_multi.cpp")
a5_lines = []
if os.path.isfile(a5_clock_cpp):
    with open(a5_clock_cpp, "r", encoding="utf-8", errors="replace") as f:
        for no, line in enumerate(f, 1):
            if any(k in line for k in ("--bytes", "stoull", "aclrtMalloc", "kMax", "4294967296", "UINT32_MAX")):
                a5_lines.append(f"{no}:{line.strip()[:100]}")
print("__MA_JSON__" + json.dumps({
    "ok": True,
    "workers": workers,
    "pr290_a5_clock_exec": os.path.isfile(a5_clock_bin) and os.access(a5_clock_bin, os.X_OK),
    "a5_clock_4g_notes": a5_lines[:12],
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

    last_err = ""
    fetch_ok = False
    for attempt in range(3):
        fproc = subprocess.run(
            [git_bin, "-c", "http.version=HTTP/1.1", "-C", str(bare_dir),
             "fetch", "--depth=1", "--force", REPO_URL,
             f"+refs/heads/{TARGET_BRANCH}:refs/heads/cleanup8p"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if fproc.returncode == 0:
            fetch_ok = True
            break
        last_err = _clean((fproc.stderr or fproc.stdout or "")[-300:], 300, key_file)
        if attempt < 2:
            time.sleep(2.0)
    if not fetch_ok:
        raise RuntimeError(f"git fetch failed after 3 attempts: {last_err}")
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

    topo_cfg = {"job_name": JOB_NAME, "pr290_install": PR290_INSTALL, "repos_dir": REPOS_DIR}
    try:
        topo_script = f"import json\nCFG = json.loads({json.dumps(json.dumps(topo_cfg))})\n" + TOPO_OCC_PY
        tres = modelarts_workers.run_entry_python(parsed["entry"], key_file, topo_script, timeout=35)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "topology_occupancy", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    try:
        archive_bytes, sync_reused = _sync_bare_repo(parsed["entry"], key_file)
    except Exception as exc:
        short_workers = [
            {k: w.get(k) for k in ("name", "ok", "npu_proc_count", "chassis_id", "server_index", "ip")}
            for w in (tres.get("workers") or [])
        ]
        return _emit_err({
            "ok": False,
            "stage": "git_sync",
            "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}",
            "workers": short_workers,
        })

    cfg = {
        "bare_repo": BARE_REPO_REMOTE,
        "src_dir": LOCAL_TMP_ROOT + "/build/cleanup8p-src",
        "build_root": LOCAL_TMP_ROOT + "/build",
        "log_dir": LOG_DIR,
        "verify_root": VERIFY_ROOT,
        "pr290_install": PR290_INSTALL,
        "sha": TARGET_SHA,
        "shim_dir": LOCAL_TMP_ROOT + "/driver-shim",
        "build_sh": REMOTE_BUILD_SH,
        "pr290_bench_sh": PR290_BENCH_SH,
        "check_status_cpp": CHECK_STATUS_CPP,
        "bench_16p_cpp": BENCH_16P_CPP,
    }
    build_script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + REMOTE_BUILD_PY
    try:
        bres = modelarts_workers.run_entry_python(parsed["entry"], key_file, build_script, timeout=400)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "build_cleanup8p", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    payload = {
        "ok": bool(bres.get("ok")),
        "elapsed_s": round(time.monotonic() - started, 2),
        "job_id": JOB_ID,
        "git_sync_reused": sync_reused,
        "git_archive_bytes": archive_bytes,
        "head": bres.get("head"),
        "builds": bres.get("builds"),
        "pr290_ready": bres.get("pr290_ready"),
        "pr290_bench_ok": bres.get("pr290_bench_ok"),
        "pr290_bench_err": bres.get("pr290_bench_err"),
        "pr290_a5_clock_exec": tres.get("pr290_a5_clock_exec"),
        "a5_clock_4g_notes": tres.get("a5_clock_4g_notes"),
        "workers": tres.get("workers"),
    }
    if not payload["ok"]:
        return _emit_err(payload)
    return _emit_ok(payload)


if __name__ == "__main__":
    raise SystemExit(main())
