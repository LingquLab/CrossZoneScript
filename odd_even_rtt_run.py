#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

def get_jump_password():
    localapp = os.environ.get("LOCALAPPDATA", "")
    cred_path = os.path.join(localapp, "GreenSSH", "ep64-7.221.134.132-8120.ssh.xml")
    ps_cmd = (
        f"$c = Import-Clixml -Path '{cred_path}'; "
        "if ($c -is [System.Management.Automation.PSCredential]) { $c.GetNetworkCredential().Password } "
        "elseif ($c -is [System.Security.SecureString]) { [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($c)) } "
        "else { Write-Output $c }"
    )
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError("PW_ERR: " + res.stderr[:500])
    return res.stdout.rstrip("\r\n")

def run_on_jump(pw, remote_sh, timeout=680):
    with tempfile.TemporaryDirectory() as td:
        bat = os.path.join(td, "askpass.cmd")
        py_exe = sys.executable
        with open(bat, "w", encoding="ascii") as f:
            f.write(f'@echo off\r\n"{py_exe}" -c "import os,sys; sys.stdout.write(os.environ[\'GREEN_SSH_PW\'])"\r\n')
        env = os.environ.copy()
        env["GREEN_SSH_PW"] = pw
        env["SSH_ASKPASS"] = bat
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = "1"
        res = subprocess.run(
            ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10",
             "-o", "PreferredAuthentications=password,keyboard-interactive,publickey",
             "-p", "8120", "root@7.221.134.132", "bash -s"],
            input=remote_sh.replace("\r\n", "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=timeout,
        )
        out = (res.stdout or b"").decode("utf-8", "replace")
        out = "".join(ch for ch in out.replace("\r", "") if ch in ("\n", "\t") or ord(ch) >= 32)
        return res.returncode, out

REMOTE_SH = r'''set -euo pipefail
WORK="/share/odd-even-drain-c79c700"
PREFIX="$WORK/prefix/install"
RTT_DIR="$WORK/rtt_probe"
RTT_BUILD="$WORK/rtt_build"
CONTAINER="megamoe_hzy_p257"

mkdir -p "$RTT_DIR"

cat > "$RTT_DIR/contract.h" <<'EOF'
#ifndef RTT_PROBE_CONTRACT_H
#define RTT_PROBE_CONTRACT_H
#include <cstddef>
#include <cstdint>

namespace RttProbe {
constexpr uint32_t kMaxCopyBytes = 7168U;
constexpr uint32_t kMaxCopies = 16U;
constexpr uint32_t kAckOffset = 131072U; // 128 KiB, 1024B aligned
constexpr uint32_t kWindowBytes = 256U * 1024U;
constexpr uint32_t kWarmups = 5U;
constexpr uint32_t kSamples = 20U;
constexpr uint32_t kTotalRounds = kWarmups + kSamples;
constexpr uint64_t kMagicBase = 0x5254540000000000ULL;

struct KernelArgs {
    uint64_t localBaseGM;    // 1024B aligned
    uint64_t peerBaseGM;     // 1024B aligned
    uint64_t outCyclesGM;    // 32B aligned, kTotalRounds * sizeof(CycleRecord)
    uint32_t dstOffsetBytes; // 0 or 512
    uint32_t copyBytes;      // 512 / 1024 / 7168
    uint32_t strideBytes;    // 512 / 1024 / 7168
    uint32_t numCopies;      // 1 / 16
    uint32_t drainMode;      // 0 = MTE3_S (EVENT_ID3), 1 = PIPE_ALL
    uint32_t role;           // 0 = initiator, 1 = responder
    uint32_t numRounds;      // kTotalRounds
    uint32_t reserved;
};

struct CycleRecord {
    uint64_t tStart;
    uint64_t tIssued;
    uint64_t tDrained;
    uint64_t tAcked;
};
} // namespace RttProbe
#endif
EOF

cat > "$RTT_DIR/kernel.cpp" <<'EOF'
#include "kernel_operator.h"
#include "contract.h"

extern "C" __global__ __aicore__ void odd_even_rtt_probe(
    GM_ADDR localBaseGM, GM_ADDR peerBaseGM, GM_ADDR outCyclesGM,
    uint32_t dstOffsetBytes, uint32_t copyBytes,
    uint32_t strideBytes, uint32_t numCopies,
    uint32_t drainMode, uint32_t role,
    uint32_t numRounds, uint32_t reserved)
{
    (void)reserved;
    if (AscendC::GetBlockIdx() != 0) { return; }

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> buf;
    pipe.InitBuffer(buf, 8192U);
    auto ubData32 = buf.Get<uint32_t>();
    auto ubData64 = buf.Get<uint64_t>();
    auto ubPoll64 = buf.Get<uint64_t>()[RttProbe::kMaxCopyBytes / 8U];          // +7168B (32B)
    auto ubAck64  = buf.Get<uint64_t>()[(RttProbe::kMaxCopyBytes + 64U) / 8U];  // +7232B (32B)
    auto ubTs64   = buf.Get<uint64_t>()[(RttProbe::kMaxCopyBytes + 128U) / 8U]; // +7296B (32B)

    const uint32_t copyWords   = copyBytes / 4U;
    const uint32_t strideWords = strideBytes / 4U;
    const uint32_t lastQwordIdx = (copyBytes / 8U) - 1U;
    const uint64_t timeoutCycles = 5000000000ULL; // 5s @ 1GHz

    if (role == 0U) {
        for (uint32_t i = 0; i < copyBytes / 8U; ++i) {
            ubData64.SetValue(i, 0xA5A5000000000000ULL | static_cast<uint64_t>(i));
        }
        AscendC::GlobalTensor<uint32_t> peerDst;
        peerDst.SetGlobalBuffer(
            reinterpret_cast<__gm__ uint32_t*>(peerBaseGM + dstOffsetBytes),
            ((numCopies - 1U) * strideBytes + copyBytes) / 4U);
        AscendC::GlobalTensor<uint64_t> localAck;
        localAck.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(localBaseGM + RttProbe::kAckOffset), 4U);
        AscendC::GlobalTensor<uint32_t> outGM;
        outGM.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t*>(outCyclesGM), numRounds * 8U);

        for (uint32_t r = 0; r < numRounds; ++r) {
            const uint64_t tok = RttProbe::kMagicBase | static_cast<uint64_t>(r + 1U);
            ubData64.SetValue(lastQwordIdx, tok);
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);

            const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
#pragma unroll 1
            for (uint32_t i = 0; i < numCopies; ++i) {
                AscendC::DataCopy(peerDst[i * strideWords], ubData32, copyWords);
            }
            const uint64_t t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());

            if (drainMode == 0U) {
                AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID3);
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID3);
            } else {
                AscendC::PipeBarrier<PIPE_ALL>();
            }
            const uint64_t t2 = static_cast<uint64_t>(AscendC::GetSystemCycle());

            uint64_t t3 = 0ULL;
            while (true) {
                AscendC::DataCopy(ubPoll64, localAck, 4U);
                AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID1);
                AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID1);
                if (ubPoll64.GetValue(0) == tok) {
                    t3 = static_cast<uint64_t>(AscendC::GetSystemCycle());
                    break;
                }
                if (static_cast<uint64_t>(AscendC::GetSystemCycle()) - t0 > timeoutCycles) {
                    t3 = 0ULL;
                    break;
                }
            }

            ubTs64.SetValue(0, t0);
            ubTs64.SetValue(1, t1);
            ubTs64.SetValue(2, t2);
            ubTs64.SetValue(3, t3);
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID2);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID2);
            AscendC::DataCopy(outGM[r * 8U], ubTs64.ReinterpretCast<uint32_t>(), 8U);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID2);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID2);
            if (t3 == 0ULL) { return; }
        }
    } else {
        const uint32_t tailOff = dstOffsetBytes + (numCopies - 1U) * strideBytes + copyBytes - 32U;
        AscendC::GlobalTensor<uint64_t> localTail;
        localTail.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(localBaseGM + tailOff), 4U);
        AscendC::GlobalTensor<uint64_t> peerAck;
        peerAck.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(peerBaseGM + RttProbe::kAckOffset), 4U);

        for (uint32_t r = 0; r < numRounds; ++r) {
            const uint64_t tok = RttProbe::kMagicBase | static_cast<uint64_t>(r + 1U);
            const uint64_t startCyc = static_cast<uint64_t>(AscendC::GetSystemCycle());
            bool ok = false;
            while (true) {
                AscendC::DataCopy(ubPoll64, localTail, 4U);
                AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID1);
                AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID1);
                if (ubPoll64.GetValue(3) == tok) {
                    ok = true;
                    break;
                }
                if (static_cast<uint64_t>(AscendC::GetSystemCycle()) - startCyc > timeoutCycles) {
                    break;
                }
            }
            if (!ok) { return; }
            ubAck64.SetValue(0, tok);
            ubAck64.SetValue(1, tok);
            ubAck64.SetValue(2, tok);
            ubAck64.SetValue(3, tok);
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID2);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID2);
            AscendC::DataCopy(peerAck, ubAck64, 4U);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID3);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID3);
        }
    }
}
EOF

cat > "$RTT_DIR/launcher.cpp" <<'EOF'
#include <acl/acl.h>
#include <runtime/kernel.h>
#include "tilexr_kernel_binary_loader.h"
#include "contract.h"
#include <mutex>

extern "C" int LaunchOddEvenRtt(aclrtStream stream, const RttProbe::KernelArgs* arguments)
{
    static std::mutex mutex;
    static void* handle = nullptr;
    static bool registered = false;
    static int8_t signature = 0;
    std::lock_guard<std::mutex> lock(mutex);
    if (!registered) {
        TileXR::KernelBinaryView view;
        if (!TileXR::LoadKernelBinary(
                reinterpret_cast<const void*>(&LaunchOddEvenRtt),
                "tilexr_odd_even_rtt.o", &view)) {
            return -1;
        }
        rtDevBinary_t binary{};
        binary.data = view.data;
        binary.length = static_cast<uint32_t>(view.size);
        binary.magic = 0x41415246;
        auto ret = rtDevBinaryRegister(&binary, &handle);
        if (ret != RT_ERROR_NONE) { return ret; }
        ret = rtFunctionRegister(handle, &signature, "odd_even_rtt_probe", "odd_even_rtt_probe", 0);
        if (ret != RT_ERROR_NONE) {
            (void)rtDevBinaryUnRegister(handle);
            handle = nullptr;
            return ret;
        }
        registered = true;
    }
    rtArgsEx_t args{};
    args.args = const_cast<RttProbe::KernelArgs*>(arguments);
    args.argsSize = sizeof(*arguments);
    rtTaskCfgInfo_t config{};
    config.schemMode = 1;
    return rtKernelLaunchWithFlagV2(&signature, 1U, &args, nullptr, stream, 0, &config);
}
EOF

cat > "$RTT_DIR/host.cpp" <<'EOF'
#include "contract.h"
#include <tilexr/comm/api.h>
#include <acl/acl.h>
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <vector>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

extern "C" int LaunchOddEvenRtt(aclrtStream, const RttProbe::KernelArgs*);

namespace {
void Check(int error, const char* action) {
    if (error != 0) throw std::runtime_error(std::string(action) + ": " + std::to_string(error));
}
void Require(bool valid, const char* action) {
    if (!valid) throw std::runtime_error(action);
}
int Integer(const char* value) {
    char* end = nullptr; errno = 0;
    long r = std::strtol(value, &end, 10);
    Require(errno == 0 && end != value && *end == '\0' && r >= 0 && r <= 65535, "invalid integer");
    return static_cast<int>(r);
}
void Transfer(int fd, void* buf, size_t bytes, bool sendData) {
    auto* p = static_cast<char*>(buf);
    while (bytes) {
        ssize_t n = sendData ? send(fd, p, bytes, MSG_NOSIGNAL) : recv(fd, p, bytes, 0);
        if (n < 0 && errno == EINTR) continue;
        Require(n > 0, "control connection closed or timed out");
        p += n; bytes -= static_cast<size_t>(n);
    }
}
void SocketTimeout(int fd) {
    timeval tv{60, 0};
    Check(setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv)), "rcvtimeo");
    Check(setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv)), "sndtimeo");
}
class Control {
public:
    Control(int rank, int world, const char* addr, int port) : rank_(rank) {
        sockaddr_in ep{}; ep.sin_family = AF_INET; ep.sin_port = htons(port);
        Require(inet_pton(AF_INET, addr, &ep.sin_addr) == 1, "bad ipv4");
        if (rank == 0) {
            int srv = socket(AF_INET, SOCK_STREAM, 0); Require(srv >= 0, "srv");
            fds_.push_back(srv);
            int reuse = 1; Check(setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)), "reuse");
            Check(bind(srv, reinterpret_cast<sockaddr*>(&ep), sizeof(ep)), "bind");
            Check(listen(srv, world), "listen");
            for (int i = 1; i < world; ++i) {
                int cli = accept(srv, nullptr, nullptr); Require(cli >= 0, "accept");
                fds_.push_back(cli); SocketTimeout(cli);
                uint32_t peer = 0; Transfer(cli, &peer, sizeof(peer), false);
            }
        } else {
            int cli = -1;
            for (int a = 0; a < 600; ++a) {
                cli = socket(AF_INET, SOCK_STREAM, 0); Require(cli >= 0, "cli");
                if (connect(cli, reinterpret_cast<sockaddr*>(&ep), sizeof(ep)) == 0) break;
                close(cli); cli = -1;
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
            }
            Require(cli >= 0, "connect timeout"); fds_.push_back(cli); SocketTimeout(cli);
            uint32_t peer = rank; Transfer(cli, &peer, sizeof(peer), true);
        }
    }
    ~Control() { for (int fd : fds_) close(fd); }
    void Barrier(uint32_t tag, bool ok) {
        uint32_t pkt[2] = {tag, ok ? 1U : 0U};
        if (rank_ == 0) {
            for (size_t i = 1; i < fds_.size(); ++i) {
                uint32_t o[2]; Transfer(fds_[i], o, sizeof(o), false);
                Require(o[0] == tag, "tag mismatch"); pkt[1] &= o[1];
            }
            for (size_t i = 1; i < fds_.size(); ++i) Transfer(fds_[i], pkt, sizeof(pkt), true);
        } else {
            Transfer(fds_[0], pkt, sizeof(pkt), true);
            Transfer(fds_[0], pkt, sizeof(pkt), false);
        }
        Require(pkt[0] == tag && pkt[1] == 1U, "barrier failed");
    }
private:
    int rank_;
    std::vector<int> fds_;
};

struct CaseSpec {
    const char* name;
    uint32_t dstOffsetBytes, copyBytes, strideBytes, numCopies;
};
constexpr CaseSpec kCases[] = {
    {"even_512_x1",  0U,   512U,  512U,  1U},
    {"odd_512_x1",   512U, 512U,  512U,  1U},
    {"even_512_x16", 0U,   512U,  1024U, 16U},
    {"odd_512_x16",  512U, 512U,  1024U, 16U},
    {"mix_1024_x16", 0U,   1024U, 1024U, 16U},
    {"row_7168_x1",  0U,   7168U, 7168U, 1U},
    {"row_7168_x16", 0U,   7168U, 7168U, 16U},
};
} // namespace

int main(int argc, char** argv) {
    try {
        Require(argc == 9, "usage: host WORLD RANK DEV IP PORT DOMAIN SENDER PEER");
        const int world = Integer(argv[1]), rank = Integer(argv[2]), dev = Integer(argv[3]);
        const int port = Integer(argv[5]), domain = Integer(argv[6]), sender = Integer(argv[7]), peer = Integer(argv[8]);
        Control control(rank, world, argv[4], port);

        TileXRCommPtr comm = nullptr;
        aclrtStream stream = nullptr;
        void* outDev = nullptr;
        Check(aclInit(nullptr), "aclInit");
        Check(aclrtSetDevice(dev), "setDevice");
        Check(aclrtCreateStream(&stream), "createStream");
        Check(TileXRCommInitRankMemoryDomain(domain, world, rank, &comm), "initMemDomain");

        TileXR::CommArgs* commArgs = nullptr;
        Check(TileXRGetCommArgsHost(comm, commArgs), "getCommArgs");
        const uint64_t alignedOffset = (TileXR::IPC_DATA_OFFSET + 1023ULL) & ~1023ULL;
        const uint64_t freq = (commArgs->extraFlag &
            (TileXR::ExtraFlag::PERF_CYCLE_A5 | TileXR::ExtraFlag::PERF_CYCLE_1GHZ))
            ? 1000000000ULL : 50000000ULL;
        const double usPerCycle = 1.0e6 / static_cast<double>(freq);

        const size_t outBytes = RttProbe::kTotalRounds * sizeof(RttProbe::CycleRecord);
        Check(aclrtMalloc(&outDev, outBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc out");

        uint8_t* localWindow = commArgs->peerMems[rank] + alignedOffset;
        uint8_t* otherWindow = commArgs->peerMems[rank == sender ? peer : sender] + alignedOffset;
        control.Barrier(1, true);

        uint32_t tag = 10;
        for (const auto& c : kCases) {
            for (uint32_t mode : {0U, 1U}) {
                Check(aclrtMemset(localWindow, RttProbe::kWindowBytes, 0, RttProbe::kWindowBytes), "clear win");
                Check(aclrtMemset(outDev, outBytes, 0, outBytes), "clear out");
                Check(aclrtSynchronizeStream(stream), "pre sync");
                control.Barrier(++tag, true);

                RttProbe::KernelArgs ka{};
                ka.localBaseGM = reinterpret_cast<uint64_t>(localWindow);
                ka.peerBaseGM = reinterpret_cast<uint64_t>(otherWindow);
                ka.outCyclesGM = reinterpret_cast<uint64_t>(outDev);
                ka.dstOffsetBytes = c.dstOffsetBytes;
                ka.copyBytes = c.copyBytes;
                ka.strideBytes = c.strideBytes;
                ka.numCopies = c.numCopies;
                ka.drainMode = mode;
                ka.role = (rank == sender) ? 0U : 1U;
                ka.numRounds = RttProbe::kTotalRounds;
                ka.reserved = 0U;

                Check(LaunchOddEvenRtt(stream, &ka), "launch");
                Check(aclrtSynchronizeStream(stream), "wait");
                control.Barrier(++tag, true);

                if (rank == sender) {
                    std::vector<RttProbe::CycleRecord> recs(RttProbe::kTotalRounds);
                    Check(aclrtMemcpy(recs.data(), outBytes, outDev, outBytes, ACL_MEMCPY_DEVICE_TO_HOST), "d2h");
                    std::vector<double> issueUs, drainUs, rttUs;
                    for (uint32_t r = RttProbe::kWarmups; r < RttProbe::kTotalRounds; ++r) {
                        Require(recs[r].tAcked > recs[r].tStart && recs[r].tDrained >= recs[r].tIssued, "invalid/timeout rtt record");
                        issueUs.push_back((recs[r].tIssued - recs[r].tStart) * usPerCycle);
                        drainUs.push_back((recs[r].tDrained - recs[r].tStart) * usPerCycle);
                        rttUs.push_back((recs[r].tAcked - recs[r].tStart) * usPerCycle);
                    }
                    auto stats = [](std::vector<double> v) {
                        std::sort(v.begin(), v.end());
                        size_t n = v.size();
                        double mean = std::accumulate(v.begin(), v.end(), 0.0) / n;
                        double p50 = (v[(n - 1) / 2] + v[n / 2]) * 0.5;
                        double p95 = v[(n * 95 + 99) / 100 - 1];
                        return std::tuple<double, double, double>(p50, p95, mean);
                    };
                    double ip50, ip95, imean, dp50, dp95, dmean, rp50, rp95, rmean;
                    std::tie(ip50, ip95, imean) = stats(issueUs);
                    std::tie(dp50, dp95, dmean) = stats(drainUs);
                    std::tie(rp50, rp95, rmean) = stats(rttUs);
                    (void)ip95; (void)imean; (void)dp95; (void)dmean;
                    std::cout << "{\"case\":\"" << c.name << "\""
                              << ",\"drain\":\"" << (mode == 0U ? "mte3_s" : "pipe_all") << "\""
                              << ",\"issue_p50_us\":" << ip50
                              << ",\"drain_p50_us\":" << dp50
                              << ",\"rtt_p50_us\":" << rp50
                              << ",\"rtt_p95_us\":" << rp95
                              << ",\"rtt_mean_us\":" << rmean << "}" << std::endl;
                }
            }
        }

        control.Barrier(++tag, true);
        Check(aclrtFree(outDev), "free out");
        Check(TileXRCommDestroy(comm), "destroy");
        Check(aclrtDestroyStream(stream), "destroy stream");
        Check(aclFinalize(), "finalize");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "rtt_probe failed: " << e.what() << std::endl;
        return 1;
    }
}
EOF

cat > "$RTT_DIR/CMakeLists.txt" <<'EOF'
cmake_minimum_required(VERSION 3.16)
project(TileXROddEvenRttProbe LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
include(GNUInstallDirs)

set(TILEXR_ROOT "/share/odd-even-drain-c79c700/src" CACHE PATH "TileXR src")
set(TILEXR_PREFIX "/share/odd-even-drain-c79c700/prefix/install" CACHE PATH "TileXR prefix")
set(ASCEND_HOME_PATH "$ENV{ASCEND_HOME_PATH}")
execute_process(COMMAND uname -m OUTPUT_VARIABLE ARCH OUTPUT_STRIP_TRAILING_WHITESPACE)
find_library(TILEXR_COMM_LIBRARY tile-comm PATHS "${TILEXR_PREFIX}/lib" "${TILEXR_PREFIX}/lib64" NO_DEFAULT_PATH REQUIRED)
find_program(BISHENG_EXECUTABLE NAMES bisheng ccec HINTS "${ASCEND_HOME_PATH}/compiler/ccec_compiler/bin" "${ASCEND_HOME_PATH}/tools/bisheng_compiler/bin" REQUIRED)
find_program(CCE_LINKER NAMES ld.lld HINTS "${ASCEND_HOME_PATH}/compiler/ccec_compiler/bin" "${ASCEND_HOME_PATH}/tools/bisheng_compiler/bin" REQUIRED)

set(CANN_INCLUDES
    "${ASCEND_HOME_PATH}/${ARCH}-linux/include"
    "${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc"
    "${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc/runtime"
    "${ASCEND_HOME_PATH}/include")
set(KERNEL_INCLUDES)
foreach(directory IN LISTS CANN_INCLUDES)
    list(APPEND KERNEL_INCLUDES "-I${directory}")
endforeach()
foreach(directory compiler/tikcpp/tikcfw compiler/tikcpp/tikcfw/interface compiler/tikcpp/tikcfw/impl ${ARCH}-linux/tikcpp/tikcfw ${ARCH}-linux/tikcpp/tikcfw/interface ${ARCH}-linux/tikcpp/tikcfw/impl ${ARCH}-linux/include/ascendc ${ARCH}-linux/ascendc/include)
    list(APPEND KERNEL_INCLUDES "-I${ASCEND_HOME_PATH}/${directory}")
endforeach()

set(KERNEL_FILE "${CMAKE_CURRENT_BINARY_DIR}/tilexr_odd_even_rtt.o")
add_custom_command(OUTPUT "${KERNEL_FILE}"
    COMMAND ${BISHENG_EXECUTABLE} -xcce -O2 -std=gnu++17 --cce-aicore-only
        --cce-aicore-arch=dav-c310-vec
        -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000
        ${KERNEL_INCLUDES} "-I${TILEXR_ROOT}/include"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/kernel.cpp" -o "${CMAKE_CURRENT_BINARY_DIR}/odd_even_rtt.rel.o"
    COMMAND ${CCE_LINKER} -m aicorelinux -Ttext=0 "${CMAKE_CURRENT_BINARY_DIR}/odd_even_rtt.rel.o" --static --allow-multiple-definition -o "${KERNEL_FILE}"
    COMMAND truncate -c -s 1048576 "${KERNEL_FILE}"
    DEPENDS kernel.cpp contract.h
    VERBATIM)
add_custom_target(odd_even_rtt_kernel DEPENDS "${KERNEL_FILE}")

add_library(tilexr-odd-even-rtt SHARED launcher.cpp "${TILEXR_ROOT}/src/common/tilexr_kernel_binary_loader.cpp")
target_include_directories(tilexr-odd-even-rtt PRIVATE ${CANN_INCLUDES} "${TILEXR_ROOT}/src/common")
target_link_directories(tilexr-odd-even-rtt PRIVATE "${ASCEND_HOME_PATH}/${ARCH}-linux/lib64" "${ASCEND_HOME_PATH}/lib64")
target_link_libraries(tilexr-odd-even-rtt PRIVATE runtime ascendcl dl pthread)

include("${TILEXR_ROOT}/src/cmake/TileXRKernelArtifact.cmake")
tilexr_attach_kernel_artifacts(tilexr-odd-even-rtt FILES "${KERNEL_FILE}" TARGETS odd_even_rtt_kernel)

add_executable(tilexr_odd_even_rtt_host host.cpp)
target_include_directories(tilexr_odd_even_rtt_host PRIVATE ${CANN_INCLUDES} "${TILEXR_ROOT}/include")
target_link_directories(tilexr_odd_even_rtt_host PRIVATE "${ASCEND_HOME_PATH}/${ARCH}-linux/lib64" "${ASCEND_HOME_PATH}/lib64")
target_link_libraries(tilexr_odd_even_rtt_host PRIVATE tilexr-odd-even-rtt "${TILEXR_COMM_LIBRARY}" ascendcl pthread)
set_target_properties(tilexr-odd-even-rtt tilexr_odd_even_rtt_host PROPERTIES INSTALL_RPATH "" SKIP_INSTALL_RPATH TRUE)
install(TARGETS tilexr-odd-even-rtt tilexr_odd_even_rtt_host LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR} RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
EOF

echo "=== STEP 1: BUILD RTT PROBE ==="
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 22 root@7.248.102.56 \
  "docker exec $CONTAINER bash -c '
    set -euo pipefail
    source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
    rm -rf $RTT_BUILD
    /usr/local/python3.12.13/bin/cmake -S $RTT_DIR -B $RTT_BUILD -DTILEXR_PREFIX=$PREFIX -DCMAKE_INSTALL_PREFIX=$PREFIX
    /usr/local/python3.12.13/bin/cmake --build $RTT_BUILD -j8
    /usr/local/python3.12.13/bin/cmake --install $RTT_BUILD
  '"

echo "=== STEP 2: MONITOR FOR 2 IDLE CROSS-POD CARDS ==="
POD1_LIST="7.248.102.56:22 7.248.102.55:22 7.248.102.54:22 7.248.102.53:2222"
POD2_LIST="7.248.102.68:22 7.248.102.67:22 7.248.102.66:22 7.248.102.65:22"

find_idle_card() {
  local list="$1"
  for item in $list; do
    local ip="${item%%:*}"
    local port="${item##*:}"
    local dev
    dev=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p "$port" root@"$ip" \
      "npu-smi info 2>/dev/null | sed -n 's/.*No running processes found in NPU \([0-7]\).*/\1/p' | head -n 1" 2>/dev/null || true)
    if [ -n "$dev" ]; then
      echo "$ip:$port:$dev"
      return 0
    fi
  done
  return 1
}

PICK1=""
PICK2=""
for attempt in $(seq 1 100); do
  PICK1=$(find_idle_card "$POD1_LIST" || true)
  PICK2=$(find_idle_card "$POD2_LIST" || true)
  if [ -n "$PICK1" ] && [ -n "$PICK2" ]; then
    echo "FOUND IDLE CROSS-POD PAIR on attempt $attempt: POD1=$PICK1 POD2=$PICK2"
    break
  fi
  echo "Attempt $attempt: waiting..."
  sleep 5
done

if [ -z "$PICK1" ] || [ -z "$PICK2" ]; then
  echo "TIMEOUT waiting for idle cross-pod cards"
  exit 1
fi

IFS=: read -r IP1 PORT1 DEV1 <<< "$PICK1"
IFS=: read -r IP2 PORT2 DEV2 <<< "$PICK2"
RUN_ID="odd_even_rtt_$(date +%s)"

run_direction() {
  local sender="$1"
  local peer="$2"
  local cport="$3"
  local comm_port="$4"
  local tag="s${sender}_p${peer}"
  echo "=== RTT DIRECTION sender=$sender -> peer=$peer (POD1 $IP1 dev$DEV1 <-> POD2 $IP2 dev$DEV2) ==="

  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p "$PORT1" root@"$IP1" \
    "docker exec $CONTAINER bash -c '
      set -euo pipefail
      source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
      mkdir -p /dev/shm/$RUN_ID/plog
      export TMPDIR=/dev/shm/$RUN_ID
      export ASCEND_PROCESS_LOG_PATH=/dev/shm/$RUN_ID/plog
      export LD_LIBRARY_PATH=$PREFIX/lib64:$PREFIX/lib:\${LD_LIBRARY_PATH:-}
      export TILEXR_COMM_ID=$IP1:$comm_port
      export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
      timeout 120 $PREFIX/bin/tilexr_odd_even_rtt_host 2 0 $DEV1 $IP1 $cport 100 $sender $peer
    '" > "/tmp/${RUN_ID}_${tag}_r0.log" 2>&1 &
  local pid0=$!

  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p "$PORT2" root@"$IP2" \
    "docker exec $CONTAINER bash -c '
      set -euo pipefail
      source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
      mkdir -p /dev/shm/$RUN_ID/plog
      export TMPDIR=/dev/shm/$RUN_ID
      export ASCEND_PROCESS_LOG_PATH=/dev/shm/$RUN_ID/plog
      export LD_LIBRARY_PATH=$PREFIX/lib64:$PREFIX/lib:\${LD_LIBRARY_PATH:-}
      export TILEXR_COMM_ID=$IP1:$comm_port
      export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
      timeout 120 $PREFIX/bin/tilexr_odd_even_rtt_host 2 1 $DEV2 $IP1 $cport 100 $sender $peer
    '" > "/tmp/${RUN_ID}_${tag}_r1.log" 2>&1 &
  local pid1=$!

  local rc0=0 rc1=0
  wait $pid0 || rc0=$?
  wait $pid1 || rc1=$?
  echo "[rank0 $IP1 dev$DEV1 rc=$rc0]"
  cat "/tmp/${RUN_ID}_${tag}_r0.log"
  echo "[rank1 $IP2 dev$DEV2 rc=$rc1]"
  cat "/tmp/${RUN_ID}_${tag}_r1.log"
  rm -f "/tmp/${RUN_ID}_${tag}_r0.log" "/tmp/${RUN_ID}_${tag}_r1.log"
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$PORT1" root@"$IP1" "rm -rf /dev/shm/$RUN_ID" 2>/dev/null || true
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$PORT2" root@"$IP2" "rm -rf /dev/shm/$RUN_ID" 2>/dev/null || true
  if [ "$rc0" -ne 0 ] || [ "$rc1" -ne 0 ]; then
    return 1
  fi
}

run_direction 0 1 29631 29730
run_direction 1 0 29641 29740
echo "=== RTT ALL DONE ==="
'''

def main():
    pw = get_jump_password()
    rc, out = run_on_jump(pw, REMOTE_SH, timeout=680)
    if rc != 0:
        sys.stderr.write(f"JUMP_RC={rc}\n" + out[-3500:])
        sys.exit(rc)
    sys.stdout.write(out[:60000])

if __name__ == "__main__":
    main()
