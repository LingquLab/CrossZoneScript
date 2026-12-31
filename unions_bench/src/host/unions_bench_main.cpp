/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：A5 Pod 128P（TileXR 底座）MEM / URMA 双后端压测 Host 驱动程序。
 *   - 支持 MEM（peer-memory）与 URMA（基础 UDMA 注册 / 大规模 Shared QP Profile v3）统一运行；
 *   - 空载调用 TileXRClockSynchronize 冻结时钟模型（可选开关），下发单次常驻纯 AICore kernel；
 *   - 测窗内零 Host 介入，事后回拷时间戳与状态块，计算端到端 Goodput、P50/P99/Max 与墙钟窗口；
 *   - 遵循严格逆序释放纪律（停流 -> 注销 kernel -> 注销 UDMA/Profile -> 销毁时钟 -> 释放显存 -> 销毁 Comm）。
 * 调用关系：由 MPI（mpirun / torchrun / srun）在各 rank 启动，通过 --plan 指定流表文件。
 * 资源与生命周期：Host 管理 ACL 设备/流、TileXR communicator、注册 HBM、时钟 detector 与输出日志，退出前全部清理。
 */

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

#include "acl/acl.h"
#include "runtime/kernel.h"
#include <tilexr/comm/api.h>
#include <tilexr/comm/types.h>
#if defined(TILEXR_UNIONS_HAS_DIAGNOSTICS) && TILEXR_UNIONS_HAS_DIAGNOSTICS == 1
#include <tilexr/diagnostics/straggler.h>
#endif

#include "../common/unions_bench_abi.h"
#include "unions_bench_plan.h"

extern "C" {
extern const unsigned char TileXRUnionsBenchMemKernelBinaryData[];
extern const std::size_t TileXRUnionsBenchMemKernelBinarySize;
extern const unsigned char TileXRUnionsBenchUrmaKernelBinaryData[];
extern const std::size_t TileXRUnionsBenchUrmaKernelBinarySize;
}

namespace {

using namespace TileXR;
using namespace TileXR::UnionsBench;

constexpr uintptr_t kMemKernelSigValue  = UINT64_C(0x5458554200001001);
constexpr uintptr_t kUrmaKernelSigValue = UINT64_C(0x5458554200001002);
constexpr const char* kMemKernelName    = "tilexr_unions_bench_mem_kernel";
constexpr const char* kUrmaKernelName   = "tilexr_unions_bench_urma_kernel";
constexpr size_t kRegionAlignBytes      = 2U * 1024U * 1024U; // 2 MiB 对齐，满足 UDMA 注册要求

struct CliOptions {
    std::string planPath;
    std::string outputDir = ".";
    int commDomain = 10;
    int deviceOverride = -1;
    bool enableClockSync = false;
    bool forceVerify = false;
    double assumedCyclesPerNs = 0.05; // 50 MHz 默认兜底（实际以时钟模型 cyclesPerSecond 为准）
};

struct AlignedDeviceBuf {
    void* rawAlloc = nullptr;
    GM_ADDR base = nullptr;
    size_t bytes = 0U;
};

struct KernelHandle {
    void* binaryHandle = nullptr;
    const void* sig = nullptr;
    bool registered = false;
};

int ReadEnvIntFirst(const char* const* names, size_t count, int fallback)
{
    for (size_t i = 0; i < count; ++i) {
        const char* v = std::getenv(names[i]);
        if (v != nullptr && v[0] != '\0') {
            return std::atoi(v);
        }
    }
    return fallback;
}

int DetectRank()
{
    const char* kNames[] = {"PMI_RANK", "OMPI_COMM_WORLD_RANK", "MV2_COMM_WORLD_RANK", "RANK"};
    return ReadEnvIntFirst(kNames, 4, 0);
}

int DetectRankSize()
{
    const char* kNames[] = {"PMI_SIZE", "OMPI_COMM_WORLD_SIZE", "MV2_COMM_WORLD_SIZE", "RANK_SIZE"};
    return ReadEnvIntFirst(kNames, 4, 1);
}

int DetectLocalRank()
{
    const char* kNames[] = {
        "MPI_LOCALRANKID", "OMPI_COMM_WORLD_LOCAL_RANK", "MV2_COMM_WORLD_LOCAL_RANK", "LOCAL_RANK"};
    return ReadEnvIntFirst(kNames, 4, 0);
}

uint64_t SteadyClockNs()
{
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(now).count());
}

bool CheckAcl(int rank, const char* step, aclError ret)
{
    if (ret == ACL_SUCCESS) {
        return true;
    }
    std::cerr << "[rank " << rank << "] ERROR: " << step << " failed, aclRet=" << ret << std::endl;
    return false;
}

bool CheckTileXR(int rank, const char* step, int ret)
{
    if (ret == TILEXR_SUCCESS) {
        return true;
    }
    std::cerr << "[rank " << rank << "] ERROR: " << step << " failed, tilexrRet=" << ret << std::endl;
    return false;
}

bool AllocAligned2M(int rank, size_t bytes, AlignedDeviceBuf& buf)
{
    const size_t total = bytes + kRegionAlignBytes - 1U;
    if (!CheckAcl(rank, "aclrtMalloc aligned 2M",
            aclrtMalloc(&buf.rawAlloc, total, ACL_MEM_MALLOC_HUGE_FIRST))) {
        return false;
    }
    const uintptr_t raw = reinterpret_cast<uintptr_t>(buf.rawAlloc);
    const uintptr_t aligned = (raw + kRegionAlignBytes - 1U) & ~(static_cast<uintptr_t>(kRegionAlignBytes) - 1U);
    buf.base = reinterpret_cast<GM_ADDR>(aligned);
    buf.bytes = bytes;
    return true;
}

void FreeAligned2M(AlignedDeviceBuf& buf)
{
    if (buf.rawAlloc != nullptr) {
        (void)aclrtFree(buf.rawAlloc);
    }
    buf = {};
}

bool RegisterPureAicoreKernel(
    int rank, const unsigned char* data, size_t size,
    const void* sig, const char* name, KernelHandle& out)
{
    rtDevBinary_t bin{};
    bin.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
    bin.version = 0U;
    bin.data = data;
    bin.length = static_cast<uint64_t>(size);
    rtError_t ret = rtDevBinaryRegister(&bin, &out.binaryHandle);
    if (ret != RT_ERROR_NONE) {
        std::cerr << "[rank " << rank << "] ERROR: rtDevBinaryRegister(" << name
                  << ") failed, ret=" << ret << std::endl;
        return false;
    }
    ret = rtFunctionRegister(out.binaryHandle, sig, name, name, 0U);
    if (ret != RT_ERROR_NONE) {
        std::cerr << "[rank " << rank << "] ERROR: rtFunctionRegister(" << name
                  << ") failed, ret=" << ret << std::endl;
        (void)rtDevBinaryUnRegister(out.binaryHandle);
        out = {};
        return false;
    }
    out.sig = sig;
    out.registered = true;
    return true;
}

void UnregisterPureAicoreKernel(KernelHandle& h)
{
    if (h.binaryHandle != nullptr) {
        (void)rtDevBinaryUnRegister(h.binaryHandle);
    }
    h = {};
}

uint8_t DeterministicPattern(int srcRank, uint64_t offset)
{
    const uint64_t h = offset * UINT64_C(1315423911) +
        static_cast<uint64_t>(srcRank + 1) * UINT64_C(2654435761);
    return static_cast<uint8_t>((h ^ (h >> 17U) ^ (h >> 31U)) & 0xFFU);
}

bool ParseCli(int argc, char** argv, CliOptions& opts)
{
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--plan" && i + 1 < argc) {
            opts.planPath = argv[++i];
        } else if (arg == "--output-dir" && i + 1 < argc) {
            opts.outputDir = argv[++i];
        } else if (arg == "--comm-domain" && i + 1 < argc) {
            opts.commDomain = std::atoi(argv[++i]);
        } else if (arg == "--device" && i + 1 < argc) {
            opts.deviceOverride = std::atoi(argv[++i]);
        } else if (arg == "--enable-clock-sync") {
            opts.enableClockSync = true;
        } else if (arg == "--verify") {
            opts.forceVerify = true;
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Usage: tilexr_unions_bench --plan <file.plan> "
                      << "[--output-dir <dir>] [--comm-domain <id>] [--device <id>] "
                      << "[--enable-clock-sync] [--verify]" << std::endl;
            return false;
        }
    }
    if (opts.planPath.empty()) {
        std::cerr << "ERROR: --plan <file.plan> is required" << std::endl;
        return false;
    }
    return true;
}

double Percentile(std::vector<double> values, double pct)
{
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    const double idx = (pct / 100.0) * static_cast<double>(values.size() - 1);
    const size_t lo = static_cast<size_t>(idx);
    const size_t hi = (lo + 1 < values.size()) ? (lo + 1) : lo;
    const double frac = idx - static_cast<double>(lo);
    return values[lo] * (1.0 - frac) + values[hi] * frac;
}

} // namespace

int main(int argc, char** argv)
{
    CliOptions opts;
    if (!ParseCli(argc, argv, opts)) {
        return 1;
    }

    const int rank = DetectRank();
    const int envRankSize = DetectRankSize();
    const int localRank = DetectLocalRank();
    const int deviceId = (opts.deviceOverride >= 0) ? opts.deviceOverride : localRank;

    LoadedTrafficPlan plan;
    std::string parseErr;
    if (!LoadTrafficPlanFile(opts.planPath, rank, plan, parseErr)) {
        std::cerr << "[rank " << rank << "] ERROR: " << parseErr << std::endl;
        return 2;
    }

    const int rankSize = static_cast<int>(plan.meta.rankSize);
    if (envRankSize != rankSize) {
        std::cerr << "[rank " << rank << "] WARNING: MPI rankSize=" << envRankSize
                  << " differs from plan rank_size=" << rankSize << std::endl;
    }

    const bool isUrma = (plan.meta.backend == kBackendUrmaUdmaPut ||
                         plan.meta.backend == kBackendUrmaUdmaGet);
    const bool doVerify = opts.forceVerify || (plan.meta.verifyData != 0U);
    const uint32_t totalRounds = plan.meta.warmupRounds + plan.meta.measuredRounds;
    const uint32_t measuredWindows = plan.meta.measuredRounds / plan.meta.windowRounds;

    // 1. 初始化 ACL、设备与独立 stream
    if (!CheckAcl(rank, "aclInit", aclInit(nullptr))) {
        return 3;
    }
    if (!CheckAcl(rank, "aclrtSetDevice", aclrtSetDevice(deviceId))) {
        (void)aclFinalize();
        return 3;
    }
    aclrtStream stream = nullptr;
    if (!CheckAcl(rank, "aclrtCreateStream", aclrtCreateStream(&stream))) {
        (void)aclrtResetDevice(deviceId);
        (void)aclFinalize();
        return 3;
    }

    TileXRCommPtr comm = nullptr;
    TileXRUDMAMemHandle udmaMemHandle = 0U;
    TileXRUDMAProfileHandle udmaProfileHandle = 0U;
    TileXRUDMAProfileView profileView{};
    AlignedDeviceBuf udmaRegion{};
    void* configDev = nullptr;
    void* sendFlowsDev = nullptr;
    void* recvFlowsDev = nullptr;
    void* recordsDev = nullptr;
    void* statusDev = nullptr;
    KernelHandle kernelHandle{};
#if defined(TILEXR_UNIONS_HAS_DIAGNOSTICS) && TILEXR_UNIONS_HAS_DIAGNOSTICS == 1
    TileXRStraggler detector = nullptr;
#endif

    int exitCode = 0;

    // 2. 创建 TileXR communicator（MEM vs URMA 独占/Shared QP）
    if (!isUrma) {
        const int bufferMiB = static_cast<int>(
            (plan.meta.bufferBytes + (1024ULL * 1024ULL) - 1U) / (1024ULL * 1024ULL));
        const int clampedMiB = bufferMiB < 8 ? 8 : (bufferMiB > 1020 ? 1020 : bufferMiB);
        if (!CheckTileXR(rank, "TileXRCommInitRankMemoryDomainWithSize",
                TileXRCommInitRankMemoryDomainWithSize(
                    opts.commDomain, clampedMiB, rankSize, rank, &comm))) {
            exitCode = 4;
        }
    } else if (plan.meta.useSharedQp != 0U) {
        if (!CheckTileXR(rank, "TileXRCommInitRankWithSharedQpDomain",
                TileXRCommInitRankWithSharedQpDomain(opts.commDomain, rankSize, rank, &comm))) {
            exitCode = 4;
        }
    } else {
        if (!CheckTileXR(rank, "TileXRCommInitRankWithDomain",
                TileXRCommInitRankWithDomain(opts.commDomain, rankSize, rank, &comm))) {
            exitCode = 4;
        }
    }

    GM_ADDR commArgsDev = nullptr;
    TileXR::CommArgs* commArgsHost = nullptr;
    if (exitCode == 0) {
        if (!CheckTileXR(rank, "TileXRGetCommArgsDev", TileXRGetCommArgsDev(comm, commArgsDev)) ||
            !CheckTileXR(rank, "TileXRGetCommArgsHost", TileXRGetCommArgsHost(comm, commArgsHost))) {
            exitCode = 5;
        }
    }

    // 3. URMA 显存分配与注册（Shared QP 模式用 Profile v3，并核验 6口/2口真实段计数）
    uint32_t actualQpCount = 0U;
    uint32_t queriedSixPortQps = 0U;
    uint32_t queriedTwoPortQps = 0U;
    if (exitCode == 0 && isUrma) {
        if (!CheckTileXR(rank, "TileXRUDMAGetQpCount", TileXRUDMAGetQpCount(comm, &actualQpCount))) {
            exitCode = 6;
        }
        if (exitCode == 0 && plan.meta.useSharedQp != 0U) {
            if (!CheckTileXR(rank, "TileXRUDMAGetSharedQpPortCounts",
                    TileXRUDMAGetSharedQpPortCounts(comm, &queriedSixPortQps, &queriedTwoPortQps))) {
                exitCode = 6;
            } else if (rank == 0) {
                std::cout << "[rank 0] Shared QP layout: total=" << actualQpCount
                          << " six_port=" << queriedSixPortQps
                          << " two_port=" << queriedTwoPortQps << std::endl;
            }
        }
        // 校验每条发送流请求的 qpBegin + qpCount 不越过实际建链 QP 数，避免未定义访问
        for (const auto& f : plan.sendFlows) {
            if (f.qpBegin + f.qpCount > actualQpCount) {
                std::cerr << "[rank " << rank << "] ERROR: flow qp range [" << f.qpBegin
                          << ", " << (f.qpBegin + f.qpCount) << ") exceeds actualQpCount="
                          << actualQpCount << std::endl;
                exitCode = 6;
                break;
            }
        }

        if (exitCode == 0 && !AllocAligned2M(rank, static_cast<size_t>(plan.meta.bufferBytes), udmaRegion)) {
            exitCode = 7;
        }
        if (exitCode == 0) {
            if (plan.meta.useSharedQp != 0U) {
                TileXRUDMAProfileDesc desc{};
                desc.version = TILEXR_UDMA_PROFILE_VERSION;
                desc.regionCount = 1U;
                desc.qpBindingCount = actualQpCount;
                desc.reserved = static_cast<uint32_t>(TileXRUDMAProfileKind::GENERIC);
                desc.regions[0].base = udmaRegion.base;
                desc.regions[0].bytes = udmaRegion.bytes;
                for (uint32_t q = 0U; q < actualQpCount; ++q) {
                    desc.qpBindings[q].localRegion = 0U;
                    desc.qpBindings[q].remoteRegion = 0U;
                }
                if (!CheckTileXR(rank, "TileXRUDMAProfileRegister",
                        TileXRUDMAProfileRegister(comm, &desc, &udmaProfileHandle)) ||
                    !CheckTileXR(rank, "TileXRUDMAProfileQuery",
                        TileXRUDMAProfileQuery(comm, udmaProfileHandle, &profileView))) {
                    exitCode = 8;
                }
            } else {
                if (!CheckTileXR(rank, "TileXRUDMARegister",
                        TileXRUDMARegister(comm, udmaRegion.base, udmaRegion.bytes, &udmaMemHandle))) {
                    exitCode = 8;
                }
            }
        }
    }

    // 4. 空载时钟校准（对齐突发或显式开启时冻结模型）
    TileXRClockDeviceModel deviceClockModel{};
    uint64_t clockErrorBoundNs = 0U;
    uint64_t cyclesPerSecond = ((commArgsHost != nullptr) &&
        ((commArgsHost->extraFlag & ExtraFlag::PERF_CYCLE_1GHZ) != 0U))
        ? UINT64_C(1000000000)
        : static_cast<uint64_t>(opts.assumedCyclesPerNs * 1e9);
    bool clockModelReady = false;
#if defined(TILEXR_UNIONS_HAS_DIAGNOSTICS) && TILEXR_UNIONS_HAS_DIAGNOSTICS == 1
    if (exitCode == 0 && (opts.enableClockSync || plan.meta.pacingMode == kPacingAlignedBurst)) {
        TileXRStragglerConfig scfg{};
        if (CheckTileXR(rank, "TileXRStragglerConfigDefault", TileXRStragglerConfigDefault(&scfg)) &&
            CheckTileXR(rank, "TileXRStragglerCreate", TileXRStragglerCreate(comm, &scfg, &detector))) {
            TileXRClockSyncResult syncRes{};
            if (CheckTileXR(rank, "TileXRClockSynchronize",
                    TileXRClockSynchronize(detector, stream, &syncRes))) {
                cyclesPerSecond = syncRes.cyclesPerSecond > 0U ? syncRes.cyclesPerSecond : cyclesPerSecond;
                clockErrorBoundNs = syncRes.precisionNs;
                TileXRClockDriftModel driftModel{};
                if (TileXRClockGetDriftModel(detector, rank, &driftModel) == TILEXR_SUCCESS &&
                    TileXRClockMakeDeviceModel(&driftModel, &deviceClockModel) == TILEXR_SUCCESS) {
                    clockModelReady = true;
                } else {
                    // 未启用 drift 训练窗口时，以当次空载校准静态偏移构造 version=1 零频偏设备模型
                    deviceClockModel.version = 1U;
                    deviceClockModel.localAnchor = 0U;
                    deviceClockModel.referenceAnchor = syncRes.ranks[rank].offsetCycles;
                    deviceClockModel.rateCorrectionQ32 = 0;
                    deviceClockModel.cyclesPerSecond = cyclesPerSecond;
                    clockModelReady = true;
                }
            }
        }
    }
#endif

    // 5. 准备本地 Flag 槽清零、URMA 预填令牌表与可选正确性校验源数据
    GM_ADDR localDataBase = isUrma ? udmaRegion.base : commArgsHost->peerMems[rank];
    if (exitCode == 0 && localDataBase == nullptr) {
        std::cerr << "[rank " << rank << "] ERROR: localDataBase is null" << std::endl;
        exitCode = 9;
    }

    if (exitCode == 0 && !plan.recvFlows.empty()) {
        const size_t flagRegionBytes = plan.recvFlows.size() * kFlagSlotStrideBytes;
        if (!CheckAcl(rank, "aclrtMemset local flag slots",
                aclrtMemset(localDataBase + plan.meta.flagBaseOffset,
                    flagRegionBytes, 0, flagRegionBytes))) {
            exitCode = 9;
        }
    }

    if (exitCode == 0 && isUrma) {
        // 每轮 32B（8×float(round)），与收端 SIMD ReduceMin<float> 严格对齐
        std::vector<float> tokenTableHost(static_cast<size_t>(totalRounds) * 8U, 0.0f);
        for (uint32_t r = 1U; r <= totalRounds; ++r) {
            const float val = static_cast<float>(r);
            for (uint32_t lane = 0U; lane < 8U; ++lane) {
                tokenTableHost[static_cast<size_t>(r - 1U) * 8U + lane] = val;
            }
        }
        const size_t tokenBytes = tokenTableHost.size() * sizeof(float);
        if (!CheckAcl(rank, "aclrtMemcpy tokenTable H2D",
                aclrtMemcpy(localDataBase + plan.meta.tokenTableOffset, tokenBytes,
                    tokenTableHost.data(), tokenBytes, ACL_MEMCPY_HOST_TO_DEVICE))) {
            exitCode = 9;
        }
    }

    if (exitCode == 0 && doVerify) {
        // 为本 rank 发送源数据填充确定性字节模式（先正确性后性能）
        for (const auto& f : plan.sendFlows) {
            const size_t checkBytes = static_cast<size_t>(
                f.msgBytes < (4ULL * 1024ULL * 1024ULL) ? f.msgBytes : (4ULL * 1024ULL * 1024ULL));
            std::vector<uint8_t> pattern(checkBytes);
            for (size_t i = 0; i < checkBytes; ++i) {
                pattern[i] = DeterministicPattern(rank, i);
            }
            if (!CheckAcl(rank, "aclrtMemcpy verify pattern H2D",
                    aclrtMemcpy(localDataBase + f.srcOffset, checkBytes,
                        pattern.data(), checkBytes, ACL_MEMCPY_HOST_TO_DEVICE))) {
                exitCode = 9;
                break;
            }
        }
    }

    // 6. 构造 BenchRunConfig 并拷贝配置、流表、记录区与双槽状态区至 GM
    int64_t nextMagic = 1;
    if (exitCode == 0) {
        (void)TileXRCommNextMagic(comm, &nextMagic);
    }

    BenchRunConfig runCfg{};
    runCfg.magic = kBenchMagic;
    runCfg.abiVersion = kBenchAbiVersion;
    runCfg.backend = plan.meta.backend;
    runCfg.pacingMode = plan.meta.pacingMode;
    runCfg.rank = static_cast<uint32_t>(rank);
    runCfg.rankSize = static_cast<uint32_t>(rankSize);
    runCfg.totalBlocks = plan.totalBlocks;
    runCfg.warmupRounds = plan.meta.warmupRounds;
    runCfg.measuredRounds = plan.meta.measuredRounds;
    runCfg.windowRounds = plan.meta.windowRounds;
    runCfg.sendFlowCount = static_cast<uint32_t>(plan.sendFlows.size());
    runCfg.recvFlowCount = static_cast<uint32_t>(plan.recvFlows.size());
    runCfg.recvCoreIdx = plan.recvCoreIdx;
    runCfg.useProfile = (isUrma && plan.meta.useSharedQp != 0U) ? 1U : 0U;
    runCfg.simtThresholdBytes = plan.meta.simtThresholdBytes;
    runCfg.flagPollBackoffCycles = plan.meta.flagPollBackoffCycles;
    runCfg.useClockSync = clockModelReady ? 1U : 0U;
    runCfg.periodNs = plan.meta.periodNs;
    runCfg.guardNs = plan.meta.guardNs;
    runCfg.magicBase = static_cast<uint64_t>(nextMagic > 0 ? nextMagic : 1);
    runCfg.flagBaseOffset = plan.meta.flagBaseOffset;
    runCfg.tokenTableOffset = plan.meta.tokenTableOffset;
    runCfg.maxWaitIterations = plan.meta.maxWaitIterations;
    runCfg.clockModel = deviceClockModel;

    const size_t sendBytesAlloc = std::max<size_t>(1U, plan.sendFlows.size()) * sizeof(SendFlowEntry);
    const size_t recvBytesAlloc = std::max<size_t>(1U, plan.recvFlows.size()) * sizeof(RecvExpectEntry);
    const size_t recordsBytesAlloc = std::max<size_t>(1U, static_cast<size_t>(measuredWindows) * 2U) *
                                     sizeof(RoundTimestampRecord);
    const size_t statusBytesAlloc = 2U * sizeof(BenchStatusBlock); // [0]=发端状态, [1]=收端状态

    if (exitCode == 0) {
        if (!CheckAcl(rank, "malloc configDev", aclrtMalloc(&configDev, sizeof(BenchRunConfig), ACL_MEM_MALLOC_HUGE_FIRST)) ||
            !CheckAcl(rank, "malloc sendFlowsDev", aclrtMalloc(&sendFlowsDev, sendBytesAlloc, ACL_MEM_MALLOC_HUGE_FIRST)) ||
            !CheckAcl(rank, "malloc recvFlowsDev", aclrtMalloc(&recvFlowsDev, recvBytesAlloc, ACL_MEM_MALLOC_HUGE_FIRST)) ||
            !CheckAcl(rank, "malloc recordsDev", aclrtMalloc(&recordsDev, recordsBytesAlloc, ACL_MEM_MALLOC_HUGE_FIRST)) ||
            !CheckAcl(rank, "malloc statusDev", aclrtMalloc(&statusDev, statusBytesAlloc, ACL_MEM_MALLOC_HUGE_FIRST))) {
            exitCode = 10;
        }
    }

    if (exitCode == 0) {
        if (!CheckAcl(rank, "copy configDev", aclrtMemcpy(configDev, sizeof(BenchRunConfig), &runCfg, sizeof(BenchRunConfig), ACL_MEMCPY_HOST_TO_DEVICE)) ||
            (!plan.sendFlows.empty() && !CheckAcl(rank, "copy sendFlowsDev",
                aclrtMemcpy(sendFlowsDev, sendBytesAlloc, plan.sendFlows.data(),
                    plan.sendFlows.size() * sizeof(SendFlowEntry), ACL_MEMCPY_HOST_TO_DEVICE))) ||
            (!plan.recvFlows.empty() && !CheckAcl(rank, "copy recvFlowsDev",
                aclrtMemcpy(recvFlowsDev, recvBytesAlloc, plan.recvFlows.data(),
                    plan.recvFlows.size() * sizeof(RecvExpectEntry), ACL_MEMCPY_HOST_TO_DEVICE))) ||
            !CheckAcl(rank, "memset recordsDev", aclrtMemset(recordsDev, recordsBytesAlloc, 0, recordsBytesAlloc)) ||
            !CheckAcl(rank, "memset statusDev", aclrtMemset(statusDev, statusBytesAlloc, 0, statusBytesAlloc))) {
            exitCode = 10;
        }
    }

    // 7. 注册并单次启动纯 AICore 常驻 Kernel（测量窗口内零 Host 介入）
    uint64_t wallStartNs = 0U;
    uint64_t wallStopNs = 0U;
    if (exitCode == 0) {
        const bool regOk = isUrma
            ? RegisterPureAicoreKernel(rank, TileXRUnionsBenchUrmaKernelBinaryData,
                TileXRUnionsBenchUrmaKernelBinarySize,
                reinterpret_cast<const void*>(kUrmaKernelSigValue), kUrmaKernelName, kernelHandle)
            : RegisterPureAicoreKernel(rank, TileXRUnionsBenchMemKernelBinaryData,
                TileXRUnionsBenchMemKernelBinarySize,
                reinterpret_cast<const void*>(kMemKernelSigValue), kMemKernelName, kernelHandle);
        if (!regOk) {
            exitCode = 11;
        }
    }

    if (exitCode == 0) {
        rtTaskCfgInfo_t cfgInfo{};
        cfgInfo.schemMode = 1;
        rtError_t launchRet = RT_ERROR_NONE;

        wallStartNs = SteadyClockNs();
        if (rank == 0) {
            std::cout << "TILEXR_UNIONS_KERNEL_START" << std::endl;
        }
        if (!isUrma) {
            struct MemKernelArgs {
                GM_ADDR commArgs;
                GM_ADDR config;
                GM_ADDR sendFlows;
                GM_ADDR recvFlows;
                GM_ADDR records;
                GM_ADDR status;
            } kargs {
                commArgsDev,
                reinterpret_cast<GM_ADDR>(configDev),
                reinterpret_cast<GM_ADDR>(sendFlowsDev),
                reinterpret_cast<GM_ADDR>(recvFlowsDev),
                reinterpret_cast<GM_ADDR>(recordsDev),
                reinterpret_cast<GM_ADDR>(statusDev)
            };
            rtArgsEx_t argsInfo{};
            argsInfo.args = &kargs;
            argsInfo.argsSize = sizeof(kargs);
            launchRet = rtKernelLaunchWithFlagV2(kernelHandle.sig, plan.totalBlocks,
                &argsInfo, nullptr, static_cast<rtStream_t>(stream), 0U, &cfgInfo);
        } else {
            struct UrmaKernelArgs {
                GM_ADDR commArgs;
                GM_ADDR profileInfo;
                GM_ADDR profileRegistry;
                GM_ADDR config;
                GM_ADDR sendFlows;
                GM_ADDR recvFlows;
                GM_ADDR records;
                GM_ADDR status;
            } kargs {
                commArgsDev,
                profileView.infoDev,
                profileView.registryDev,
                reinterpret_cast<GM_ADDR>(configDev),
                reinterpret_cast<GM_ADDR>(sendFlowsDev),
                reinterpret_cast<GM_ADDR>(recvFlowsDev),
                reinterpret_cast<GM_ADDR>(recordsDev),
                reinterpret_cast<GM_ADDR>(statusDev)
            };
            rtArgsEx_t argsInfo{};
            argsInfo.args = &kargs;
            argsInfo.argsSize = sizeof(kargs);
            launchRet = rtKernelLaunchWithFlagV2(kernelHandle.sig, plan.totalBlocks,
                &argsInfo, nullptr, static_cast<rtStream_t>(stream), 0U, &cfgInfo);
        }

        if (launchRet != RT_ERROR_NONE) {
            std::cerr << "[rank " << rank << "] ERROR: rtKernelLaunchWithFlagV2 failed, ret="
                      << launchRet << std::endl;
            exitCode = 12;
        } else if (!CheckAcl(rank, "aclrtSynchronizeStream", aclrtSynchronizeStream(stream))) {
            exitCode = 12;
        }
        wallStopNs = SteadyClockNs();
    }

    // 8. 回收双槽状态块与时间戳数组、计算 Goodput / P50 / P99 / Max 并校验数据
    if (exitCode == 0) {
        BenchStatusBlock statusHost[2] = {};
        std::vector<RoundTimestampRecord> recordsHost(static_cast<size_t>(measuredWindows) * 2U);
        if (!CheckAcl(rank, "copy status D2H",
                aclrtMemcpy(statusHost, sizeof(statusHost), statusDev, sizeof(statusHost),
                    ACL_MEMCPY_DEVICE_TO_HOST)) ||
            !CheckAcl(rank, "copy records D2H",
                aclrtMemcpy(recordsHost.data(), recordsHost.size() * sizeof(RoundTimestampRecord),
                    recordsDev, recordsHost.size() * sizeof(RoundTimestampRecord),
                    ACL_MEMCPY_DEVICE_TO_HOST))) {
            exitCode = 13;
        } else {
            const bool sendOk = plan.sendFlows.empty() ||
                (statusHost[0].magic == kBenchMagic && statusHost[0].statusCode == kBenchOk);
            const bool recvOk = plan.recvFlows.empty() ||
                (statusHost[1].magic == kBenchMagic && statusHost[1].statusCode == kBenchOk);
            if (!sendOk || !recvOk) {
                std::cerr << "[rank " << rank << "] ERROR: kernel failed"
                          << " sendStatus=" << statusHost[0].statusCode
                          << " sendDetail=" << statusHost[0].detailCode
                          << " recvStatus=" << statusHost[1].statusCode
                          << " recvDetail=" << statusHost[1].detailCode << std::endl;
                exitCode = 14;
            }

            bool dataVerifyPass = true;
            if (exitCode == 0 && doVerify) {
                constexpr uint64_t kVerifyCapBytes = 4ULL * 1024ULL * 1024ULL;
                for (const auto& r : plan.recvFlows) {
                    // 发端仅初始化前 4 MiB 校验前缀，收端只核对与前 4 MiB 重叠的分片区间
                    if (r.reserved[0] >= kVerifyCapBytes || r.expectedBytes == 0U) {
                        continue;
                    }
                    const uint64_t maxOverlap = kVerifyCapBytes - r.reserved[0];
                    const size_t checkBytes = static_cast<size_t>(
                        r.expectedBytes < maxOverlap ? r.expectedBytes : maxOverlap);
                    std::vector<uint8_t> got(checkBytes);
                    if (!CheckAcl(rank, "verify D2H",
                            aclrtMemcpy(got.data(), checkBytes, localDataBase + r.dstOffset,
                                checkBytes, ACL_MEMCPY_DEVICE_TO_HOST))) {
                        dataVerifyPass = false;
                        break;
                    }
                    for (size_t i = 0; i < checkBytes; ++i) {
                        const uint8_t exp = DeterministicPattern(r.srcRank, r.reserved[0] + i);
                        if (got[i] != exp) {
                            std::cerr << "[rank " << rank << "] ERROR: verify mismatch from src="
                                      << r.srcRank << " slot=" << r.slotIndex
                                      << " offset=" << i
                                      << " got=" << static_cast<uint32_t>(got[i])
                                      << " exp=" << static_cast<uint32_t>(exp) << std::endl;
                            dataVerifyPass = false;
                            break;
                        }
                    }
                    if (!dataVerifyPass) {
                        break;
                    }
                }
            }

            // 计算窗口级 Goodput + 整段跨度稳态 Goodput + ALIGNED_BURST 滑拍检测
            const double nsPerCycle = (cyclesPerSecond > 0U)
                ? (1e9 / static_cast<double>(cyclesPerSecond)) : (1.0 / opts.assumedCyclesPerNs);
            std::vector<double> windowLatUs;
            std::vector<double> windowBwGBps;
            double spanGoodputGBps = 0.0;
            uint32_t missedTicks = 0U;
            const double windowRecvBytes =
                static_cast<double>(plan.totalRecvBytesPerRound) * static_cast<double>(plan.meta.windowRounds);
            const double windowSendBytes =
                static_cast<double>(plan.totalSendBytesPerRound) * static_cast<double>(plan.meta.windowRounds);

            if (!plan.recvFlows.empty() && plan.meta.pacingMode == kPacingContinuous) {
                const uint64_t tWarmupDone = statusHost[1].firstSendCycle;
                const uint64_t tFirst = recordsHost[measuredWindows].recvDoneCycle;
                const uint64_t tLast = recordsHost[measuredWindows * 2U - 1U].recvDoneCycle;
                if (tWarmupDone > 0U && tLast > tWarmupDone) {
                    const double spanNs = static_cast<double>(tLast - tWarmupDone) * nsPerCycle;
                    spanGoodputGBps = (windowRecvBytes * static_cast<double>(measuredWindows)) / spanNs;
                } else if (measuredWindows >= 2U && tLast > tFirst) {
                    const double spanNs = static_cast<double>(tLast - tFirst) * nsPerCycle;
                    spanGoodputGBps = (windowRecvBytes * static_cast<double>(measuredWindows - 1U)) / spanNs;
                }
                if (tWarmupDone > 0U && tFirst > tWarmupDone) {
                    const double dtNs = static_cast<double>(tFirst - tWarmupDone) * nsPerCycle;
                    windowLatUs.push_back(dtNs / 1e3);
                    windowBwGBps.push_back(windowRecvBytes / dtNs);
                }
                for (uint32_t w = 1U; w < measuredWindows; ++w) {
                    const uint64_t tPrev = recordsHost[measuredWindows + w - 1U].recvDoneCycle;
                    const uint64_t tCur = recordsHost[measuredWindows + w].recvDoneCycle;
                    if (tCur > tPrev) {
                        const double dtNs = static_cast<double>(tCur - tPrev) * nsPerCycle;
                        windowLatUs.push_back(dtNs / 1e3);
                        windowBwGBps.push_back(windowRecvBytes / dtNs);
                    }
                }
            } else if (!plan.recvFlows.empty() && plan.meta.pacingMode == kPacingAlignedBurst) {
                // 齐射模式：支持双工 All2All 与纯收端（K-to-1），并显式统计超过 0.9*periodNs 的滑拍轮次
                const double slipThresholdNs = static_cast<double>(plan.meta.periodNs) * 0.9;
                for (uint32_t w = 0U; w < measuredWindows; ++w) {
                    const uint64_t recvStart = recordsHost[measuredWindows + w].sendStartCycle;
                    const uint64_t sendStart = !plan.sendFlows.empty() ? recordsHost[w].sendStartCycle : 0U;
                    const uint64_t tStart = (recvStart > 0U) ? recvStart : sendStart;
                    const uint64_t tEnd = recordsHost[measuredWindows + w].recvDoneCycle;
                    if (tStart > 0U && tEnd > tStart) {
                        const double dtNs = static_cast<double>(tEnd - tStart) * nsPerCycle;
                        if (slipThresholdNs > 0.0 && dtNs >= slipThresholdNs) {
                            ++missedTicks;
                        }
                        windowLatUs.push_back(dtNs / 1e3);
                        windowBwGBps.push_back(windowRecvBytes / dtNs);
                    }
                }
                spanGoodputGBps = Percentile(windowBwGBps, 50.0);
            } else if (!plan.sendFlows.empty()) {
                if (measuredWindows >= 2U && plan.meta.pacingMode == kPacingContinuous) {
                    const uint64_t tFirst = recordsHost[0U].sendIssueCycle;
                    const uint64_t tLast = recordsHost[measuredWindows - 1U].sendIssueCycle;
                    if (tLast > tFirst) {
                        const double spanNs = static_cast<double>(tLast - tFirst) * nsPerCycle;
                        spanGoodputGBps = (windowSendBytes * static_cast<double>(measuredWindows - 1U)) / spanNs;
                    }
                    for (uint32_t w = 1U; w < measuredWindows; ++w) {
                        const uint64_t tPrev = recordsHost[w - 1U].sendIssueCycle;
                        const uint64_t tCur = recordsHost[w].sendIssueCycle;
                        if (tCur > tPrev) {
                            const double dtNs = static_cast<double>(tCur - tPrev) * nsPerCycle;
                            windowLatUs.push_back(dtNs / 1e3);
                            windowBwGBps.push_back(windowSendBytes / dtNs);
                        }
                    }
                } else {
                    for (uint32_t w = 0U; w < measuredWindows; ++w) {
                        const uint64_t tStart = recordsHost[w].sendStartCycle;
                        const uint64_t tEnd = recordsHost[w].sendIssueCycle;
                        if (tEnd > tStart) {
                            const double dtNs = static_cast<double>(tEnd - tStart) * nsPerCycle;
                            windowLatUs.push_back(dtNs / 1e3);
                            windowBwGBps.push_back(static_cast<double>(plan.totalSendBytesPerRound) / dtNs);
                        }
                    }
                    spanGoodputGBps = Percentile(windowBwGBps, 50.0);
                }
            }

            const double wallElapsedMs = static_cast<double>(wallStopNs - wallStartNs) / 1e6;
            const double totalBytesWall = (!plan.recvFlows.empty()
                ? static_cast<double>(plan.totalRecvBytesPerRound)
                : static_cast<double>(plan.totalSendBytesPerRound)) * static_cast<double>(totalRounds);
            const double wallGoodputGBps = (wallStopNs > wallStartNs)
                ? (totalBytesWall / static_cast<double>(wallStopNs - wallStartNs)) : 0.0;
            const double p50Us = Percentile(windowLatUs, 50.0);
            const double p99Us = Percentile(windowLatUs, 99.0);
            const double maxUs = Percentile(windowLatUs, 100.0);
            const double bwMed = Percentile(windowBwGBps, 50.0);
            const double bwMin = Percentile(windowBwGBps, 0.0);
            const double bwMax = Percentile(windowBwGBps, 100.0);

            std::ostringstream json;
            json << std::fixed << std::setprecision(4)
                 << "{"
                 << "\"rank\":" << rank << ","
                 << "\"device\":" << deviceId << ","
                 << "\"backend\":\"" << (isUrma ? "URMA" : "MEM") << "\","
                 << "\"stage\":\"" << plan.meta.stage << "\","
                 << "\"pattern\":\"" << plan.meta.pattern << "\","
                 << "\"rank_size\":" << rankSize << ","
                 << "\"card_class\":\"" << plan.meta.cardClass << "\","
                 << "\"intra_inter_ratio\":\"" << plan.meta.intraInterRatio << "\","
                 << "\"clos6_clos2_bytes_ratio\":\"" << plan.meta.clos6Clos2BytesRatio << "\","
                 << "\"qp_count_clos6\":" << (queriedSixPortQps > 0U ? queriedSixPortQps : plan.meta.qpCountClos6) << ","
                 << "\"qp_count_clos2\":" << (queriedTwoPortQps > 0U ? queriedTwoPortQps : plan.meta.qpCountClos2) << ","
                 << "\"total_blocks\":" << plan.totalBlocks << ","
                 << "\"send_bytes_per_round\":" << plan.totalSendBytesPerRound << ","
                 << "\"recv_bytes_per_round\":" << plan.totalRecvBytesPerRound << ","
                 << "\"warmup_rounds\":" << plan.meta.warmupRounds << ","
                 << "\"measured_rounds\":" << plan.meta.measuredRounds << ","
                 << "\"window_rounds\":" << plan.meta.windowRounds << ","
                 << "\"e2e_goodput_GBps_median\":" << bwMed << ","
                 << "\"span_goodput_GBps\":" << spanGoodputGBps << ","
                 << "\"e2e_goodput_GBps_min\":" << bwMin << ","
                 << "\"e2e_goodput_GBps_max\":" << bwMax << ","
                 << "\"p50_us\":" << p50Us << ","
                 << "\"p99_us\":" << p99Us << ","
                 << "\"max_us\":" << maxUs << ","
                 << "\"wall_start_ns\":" << wallStartNs << ","
                 << "\"wall_stop_ns\":" << wallStopNs << ","
                 << "\"wall_elapsed_ms\":" << wallElapsedMs << ","
                 << "\"wall_goodput_GBps\":" << wallGoodputGBps << ","
                 << "\"missed_ticks\":" << missedTicks << ","
                 << "\"clock_err_bound_ns\":" << clockErrorBoundNs << ","
                 << "\"data_verify_pass\":" << (dataVerifyPass ? "true" : "false")
                 << "}";

            std::cout << "TILEXR_UNIONS_BENCH " << json.str() << std::endl;

            const std::string outPath = opts.outputDir + "/rank-" + std::to_string(rank) + ".jsonl";
            std::ofstream outFile(outPath, std::ios::app);
            if (outFile.is_open()) {
                outFile << json.str() << "\n";
            }
            if (!dataVerifyPass) {
                exitCode = 15;
            }
        }
    }

    // 9. 严格逆序释放（停流 -> 注销 kernel -> 注销 Profile/Memory -> 销毁时钟 -> 释放显存 -> 销毁 Comm）
    (void)aclrtSynchronizeStream(stream);
    UnregisterPureAicoreKernel(kernelHandle);
    if (udmaProfileHandle != 0U && comm != nullptr) {
        (void)TileXRUDMAProfileUnregister(comm, udmaProfileHandle);
    }
    if (udmaMemHandle != 0U && comm != nullptr) {
        (void)TileXRUDMAUnregister(comm, udmaMemHandle);
    }
#if defined(TILEXR_UNIONS_HAS_DIAGNOSTICS) && TILEXR_UNIONS_HAS_DIAGNOSTICS == 1
    if (detector != nullptr) {
        (void)TileXRStragglerDestroy(detector);
    }
#endif
    if (statusDev != nullptr) (void)aclrtFree(statusDev);
    if (recordsDev != nullptr) (void)aclrtFree(recordsDev);
    if (recvFlowsDev != nullptr) (void)aclrtFree(recvFlowsDev);
    if (sendFlowsDev != nullptr) (void)aclrtFree(sendFlowsDev);
    if (configDev != nullptr) (void)aclrtFree(configDev);
    FreeAligned2M(udmaRegion);
    if (comm != nullptr) {
        (void)TileXRCommDestroy(comm);
    }
    (void)aclrtDestroyStream(stream);
    (void)aclrtResetDevice(deviceId);
    (void)aclFinalize();
    return exitCode;
}
