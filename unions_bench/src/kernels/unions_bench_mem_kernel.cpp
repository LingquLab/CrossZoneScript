/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：A5 Pod MEM 后端低时延压测纯 AICore kernel。
 *   - 连续中大包走 2-Buffer Ping-Pong MTE2->UB->MTE3 流水，使用独立 EVENT_ID0/1 轮转，热路径零 PipeBarrier；
 *   - 小包/离散流支持开启 A5 SIMT（TILEXR_UNIONS_ENABLE_SIMT=1）多线程合并直写；
 *   - 核间静态分工，测量窗口内零 Host 同步、零全核 SyncAll；
 *   - 接收专用核通过单次跨步 MTE2 + SIMD ReduceMin<float> 批量检测全部 peer 的 Tail Flag，消除标量循环。
 * 调用关系：由 unions_bench_main.cpp 通过 rtKernelLaunchWithFlagV2 启动。
 * 资源与生命周期：只读写 Host 下发的 CommArgs::peerMems[] 与配置/记录缓冲，不分配也不释放 GM 资源。
 */

#include "kernel_operator.h"
#include <tilexr/comm/args.h>
#include <tilexr/diagnostics/device/clock.h>
#include "../common/unions_bench_abi.h"
#include "unions_bench_device_common.h"

namespace {

using namespace TileXR;
using namespace TileXR::UnionsBench;

// 双缓冲 Ping-Pong：单块 88 KiB，双块 176 KiB（严格低于 190 KiB UB 红线，比 64 KiB 减少 27% 块切分与同步次数）
constexpr uint32_t kMemNumBufs = 2U;
constexpr uint32_t kMemTileBytes = 88U * 1024U;
constexpr uint32_t kMemCopyUnitBytes = 32U;

// 双缓冲流水搬运：srcGm -> UB[0/1] -> dstGm，无 PipeBarrier<PIPE_ALL>，交替使用 EVENT_ID0/1 隐藏搬运延迟；
// waitAtEnd=false 时轮间不插 MTE3_S，仅在窗口边界写 Tail Flag 前执行一次收尾同步。
__attribute__((always_inline)) inline __aicore__ void CopyGm2GmPingPong(
    __gm__ uint8_t* dstPtr,
    __gm__ uint8_t* srcPtr,
    uint64_t bytes,
    const AscendC::LocalTensor<uint8_t>& buf0,
    const AscendC::LocalTensor<uint8_t>& buf1,
    bool waitAtEnd)
{
    if (bytes == 0U) {
        return;
    }

    const uint64_t totalChunks = (bytes + kMemTileBytes - 1U) / kMemTileBytes;

    const uint32_t firstBytes = bytes < kMemTileBytes ? static_cast<uint32_t>(bytes) : kMemTileBytes;
    const uint32_t firstAligned = (firstBytes + kMemCopyUnitBytes - 1U) / kMemCopyUnitBytes * kMemCopyUnitBytes;
    {
        AscendC::GlobalTensor<uint8_t> srcGm;
        srcGm.SetGlobalBuffer(srcPtr, firstAligned);
        AscendC::DataCopy(buf0, srcGm, firstAligned);
        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
    }

    for (uint64_t chunk = 0U; chunk < totalChunks; ++chunk) {
        const uint32_t curSlot = static_cast<uint32_t>(chunk & 1U);
        const uint32_t nextSlot = curSlot ^ 1U;
        const int32_t curEv = curSlot == 0U ? EVENT_ID0 : EVENT_ID1;
        const int32_t nextEv = nextSlot == 0U ? EVENT_ID0 : EVENT_ID1;

        if (chunk + 1U < totalChunks) {
            const uint64_t nextOff = (chunk + 1U) * kMemTileBytes;
            const uint64_t rem = bytes - nextOff;
            const uint32_t nextBytes = rem < kMemTileBytes ? static_cast<uint32_t>(rem) : kMemTileBytes;
            const uint32_t nextAligned = (nextBytes + kMemCopyUnitBytes - 1U) / kMemCopyUnitBytes * kMemCopyUnitBytes;
            if (chunk >= 1U) {
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(nextEv);
            }
            AscendC::GlobalTensor<uint8_t> nextSrcGm;
            nextSrcGm.SetGlobalBuffer(srcPtr + nextOff, nextAligned);
            AscendC::DataCopy(nextSlot == 0U ? buf0 : buf1, nextSrcGm, nextAligned);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(nextEv);
        }

        const uint64_t curOff = chunk * kMemTileBytes;
        const uint64_t curRem = bytes - curOff;
        const uint32_t curBytes = curRem < kMemTileBytes ? static_cast<uint32_t>(curRem) : kMemTileBytes;
        const uint32_t curAligned = (curBytes + kMemCopyUnitBytes - 1U) / kMemCopyUnitBytes * kMemCopyUnitBytes;

        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(curEv);
        AscendC::GlobalTensor<uint8_t> curDstGm;
        curDstGm.SetGlobalBuffer(dstPtr + curOff, curAligned);
        AscendC::DataCopy(curDstGm, curSlot == 0U ? buf0 : buf1, curAligned);
        // 标记写完成供下一块或下一轮复用 UB，不阻塞标量流水线
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(curEv);
    }

    // 排空最后两块 UB 的复用信号，保证下一轮首两块 MTE2 不与上轮末两块 MTE3 冲突
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    if (totalChunks >= 2U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    }

    if (waitAtEnd) {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID2);
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID2);
    }
}

// 计算当前 AIV block 负责的 512B 对齐字节分片，零核间通信
__attribute__((always_inline)) inline __aicore__ void SliceFlowForCore(
    uint64_t totalBytes, uint32_t localCoreIdx, uint32_t coreCount,
    uint64_t& sliceOffset, uint64_t& sliceBytes)
{
    constexpr uint64_t kAlign = 512U;
    if (coreCount <= 1U || totalBytes <= kAlign) {
        sliceOffset = 0U;
        sliceBytes = (localCoreIdx == 0U) ? totalBytes : 0U;
        return;
    }
    const uint64_t totalBlocks = (totalBytes + kAlign - 1U) / kAlign;
    const uint64_t baseBlocks = totalBlocks / coreCount;
    const uint64_t extra = totalBlocks % coreCount;
    const uint64_t myBlocks = baseBlocks + (localCoreIdx < extra ? 1U : 0U);
    const uint64_t startBlock = localCoreIdx * baseBlocks + (localCoreIdx < extra ? localCoreIdx : extra);
    sliceOffset = startBlock * kAlign;
    if (sliceOffset >= totalBytes) {
        sliceBytes = 0U;
        return;
    }
    const uint64_t maxBytes = myBlocks * kAlign;
    const uint64_t rem = totalBytes - sliceOffset;
    sliceBytes = maxBytes < rem ? maxBytes : rem;
}

} // namespace

extern "C" __global__ __aicore__ void tilexr_unions_bench_mem_kernel(
    GM_ADDR commArgsGM,
    GM_ADDR configGM,
    GM_ADDR sendFlowsGM,
    GM_ADDR recvFlowsGM,
    GM_ADDR recordsGM,
    GM_ADDR statusGM)
{
    const uint32_t blockIdx = static_cast<uint32_t>(AscendC::GetBlockIdx());
    auto args = reinterpret_cast<const __gm__ CommArgs*>(commArgsGM);
    auto cfgGm = reinterpret_cast<const __gm__ BenchRunConfig*>(configGM);
    auto sendFlows = reinterpret_cast<const __gm__ SendFlowEntry*>(sendFlowsGM);
    (void)recvFlowsGM;
    auto records = reinterpret_cast<__gm__ RoundTimestampRecord*>(recordsGM);
    auto statusOut = reinterpret_cast<__gm__ BenchStatusBlock*>(statusGM);

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> statusBuf;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tsBuf;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tokenBuf;
    pipe.InitBuffer(statusBuf, sizeof(BenchStatusBlock));
    pipe.InitBuffer(tsBuf, sizeof(RoundTimestampRecord));
    pipe.InitBuffer(tokenBuf, kFlagBlockBytes);
    auto statusUb = statusBuf.Get<uint64_t>();
    auto tsUb = tsBuf.Get<uint64_t>();
    auto tokenUb = tokenBuf.Get<float>();

    if (args == nullptr || cfgGm == nullptr || statusOut == nullptr) {
        return;
    }

    // 读取配置至本核寄存器/栈，后续热循环零 GM 配置访问
    const BenchRunConfig cfg = LoadBenchRunConfig(cfgGm);
    if (cfg.magic != kBenchMagic || cfg.abiVersion != kBenchAbiVersion ||
        (cfg.backend != kBackendMemMteWrite && cfg.backend != kBackendMemMteRead) ||
        cfg.sendFlowCount > kMaxSendFlowsPerRank || cfg.recvFlowCount > kMaxRecvFlowsPerRank ||
        cfg.windowRounds == 0U) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrInvalidConfig,
                0U, blockIdx, 0U, cfg.abiVersion, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    __gm__ uint8_t* localPeerMem = args->peerMems[args->rank];
    if (localPeerMem == nullptr) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPeerMemNull,
                0U, blockIdx, 0U, static_cast<uint64_t>(args->rank), 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    const bool isRecvCore = (cfg.recvFlowCount > 0U && blockIdx == cfg.recvCoreIdx);
    const uint32_t totalRounds = cfg.warmupRounds + cfg.measuredRounds;

    // 接收专用核：用单次跨步 MTE2 + SIMD ReduceMin<float> 批量检测所有 peer 的 Tail Flag
    if (isRecvCore) {
        AscendC::TBuf<AscendC::QuePosition::VECCALC> flagBuf;
        AscendC::TBuf<AscendC::QuePosition::VECCALC> reduceOutBuf;
        AscendC::TBuf<AscendC::QuePosition::VECCALC> reduceWorkBuf;
        const uint32_t flagBytes = cfg.recvFlowCount * kFlagBlockBytes;
        const uint32_t workBytes = flagBytes < 256U ? 256U : flagBytes;
        pipe.InitBuffer(flagBuf, flagBytes);
        pipe.InitBuffer(reduceOutBuf, 32U);
        pipe.InitBuffer(reduceWorkBuf, workBytes);

        auto flagUb = flagBuf.Get<float>();
        auto reduceOutUb = reduceOutBuf.Get<float>();
        auto reduceWorkUb = reduceWorkBuf.Get<float>();

        __gm__ uint8_t* localFlagBase = localPeerMem + cfg.flagBaseOffset;
        uint32_t recordCursor = 0U;
        uint64_t lastRecvCycle = 0U;
        uint32_t completedWindows = 0U;

        for (uint32_t round = cfg.windowRounds; round <= totalRounds; round += cfg.windowRounds) {
            const bool ok = WaitAllRecvFlagsSimd(
                pipe, localFlagBase, cfg.recvFlowCount, round,
                cfg.flagPollBackoffCycles, cfg.maxWaitIterations,
                flagUb, reduceOutUb, reduceWorkUb);
            if (!ok) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrRecvTimeout,
                    completedWindows, blockIdx, 0U, round, 0U, 0U, 0U, lastRecvCycle, 0, 0);
                return;
            }
            const uint64_t doneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
            lastRecvCycle = doneCycle;
            ++completedWindows;

            if (round > cfg.warmupRounds && records != nullptr) {
                // 接收核只写 recvDoneCycle 对应的记录槽（发送核 0 若非本核则写前 3 字段到独立偏移或同槽）
                // 为避免跨核写同一 32B 槽竞争，发送记录存放在 [0 .. numWindows)，接收记录存放在 [numWindows .. 2*numWindows)
                const uint32_t measuredWindows = cfg.measuredRounds / cfg.windowRounds;
                StoreTimestampRecordMte3(pipe, tsUb, records,
                    measuredWindows + recordCursor,
                    static_cast<uint64_t>(round - cfg.warmupRounds),
                    0U, 0U, doneCycle);
                ++recordCursor;
            }
        }

        StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, 0U, lastRecvCycle, 0, 0);
        return;
    }

    // 发送核：仅初始化 2-Buffer Ping-Pong UB（128 KiB），热循环零动态分配
    AscendC::TBuf<AscendC::QuePosition::VECCALC> copyBuf0;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> copyBuf1;
    pipe.InitBuffer(copyBuf0, kMemTileBytes);
    pipe.InitBuffer(copyBuf1, kMemTileBytes);
    auto ub0 = copyBuf0.Get<uint8_t>();
    auto ub1 = copyBuf1.Get<uint8_t>();

    // 预筛本核负责的流索引，避免每轮遍历无关流
    uint32_t myFlows[kMaxSendFlowsPerRank];
    uint32_t myFlowCount = 0U;
    for (uint32_t f = 0U; f < cfg.sendFlowCount; ++f) {
        const uint32_t begin = sendFlows[f].coreBegin;
        const uint32_t count = sendFlows[f].coreCount;
        if (blockIdx >= begin && blockIdx < begin + count) {
            myFlows[myFlowCount++] = f;
        }
    }

    if (myFlowCount == 0U) {
        if (blockIdx == 0U && cfg.recvFlowCount == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
                cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    uint64_t totalSentBytes = 0U;
    uint64_t firstSendCycle = 0U;
    int64_t firstTickTarget = 0;
    int64_t lastTickTarget = 0;
    uint32_t recordCursor = 0U;
    const bool isPrimarySender = (blockIdx == sendFlows[0].coreBegin);

    for (uint32_t round = 1U; round <= totalRounds; ++round) {
        // 对齐突发模式：在发包前使用 TileXRClockSleepUntilTick 亚微秒对齐
        if (cfg.pacingMode == kPacingAlignedBurst && cfg.useClockSync != 0U) {
            int64_t targetTick = 0;
            const int clkRet = TileXRClockSleepUntilTick(
                cfg.clockModel, cfg.periodNs, cfg.guardNs, targetTick);
            if (clkRet != TILEXR_SUCCESS) {
                if (isPrimarySender) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrClockFailed,
                        round - 1U, blockIdx, 0U, static_cast<uint64_t>(clkRet),
                        totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                }
                return;
            }
            if (round == cfg.warmupRounds + 1U) {
                firstTickTarget = targetTick;
            }
            lastTickTarget = targetTick;
        }

        const uint64_t roundStartCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (round == cfg.warmupRounds + 1U) {
            firstSendCycle = roundStartCycle;
        }

        const bool isWindowBoundary = (round % cfg.windowRounds) == 0U;

        for (uint32_t idx = 0U; idx < myFlowCount; ++idx) {
            const uint32_t flowId = myFlows[idx];
            const SendFlowEntry flow = LoadSendFlowEntry(sendFlows + flowId);
            if (flow.dstRank < 0 || flow.dstRank >= args->rankSize) {
                if (isPrimarySender) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrOutOfRange,
                        round - 1U, blockIdx, flowId, static_cast<uint64_t>(flow.dstRank),
                        totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                }
                return;
            }
            __gm__ uint8_t* peerBase = args->peerMems[flow.dstRank];
            if (peerBase == nullptr) {
                if (isPrimarySender) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPeerMemNull,
                        round - 1U, blockIdx, flowId, static_cast<uint64_t>(flow.dstRank),
                        totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                }
                return;
            }

            const uint32_t localCoreIdx = blockIdx - flow.coreBegin;
            uint64_t sliceOff = 0U;
            uint64_t sliceBytes = 0U;
            SliceFlowForCore(flow.msgBytes, localCoreIdx, flow.coreCount, sliceOff, sliceBytes);

            if (sliceBytes > 0U) {
                __gm__ uint8_t* srcPtr = (cfg.backend == kBackendMemMteWrite)
                    ? (localPeerMem + flow.srcOffset + sliceOff)
                    : (peerBase + flow.srcOffset + sliceOff);
                __gm__ uint8_t* dstPtr = (cfg.backend == kBackendMemMteWrite)
                    ? (peerBase + flow.dstOffset + sliceOff)
                    : (localPeerMem + flow.dstOffset + sliceOff);

#if defined(TILEXR_UNIONS_ENABLE_SIMT) && TILEXR_UNIONS_ENABLE_SIMT == 1
                if (cfg.simtThresholdBytes > 0U && sliceBytes <= cfg.simtThresholdBytes &&
                    (sliceBytes % sizeof(uint64_t)) == 0U) {
                    AscendC::Simt::VF_CALL<SimtCoalescedCopyU64Vf>(
                        AscendC::Simt::Dim3{256U, 1U, 1U},
                        reinterpret_cast<__gm__ uint64_t*>(dstPtr),
                        reinterpret_cast<const __gm__ uint64_t*>(srcPtr),
                        sliceBytes / sizeof(uint64_t));
                } else {
                    CopyGm2GmPingPong(dstPtr, srcPtr, sliceBytes, ub0, ub1, isWindowBoundary);
                }
#else
                CopyGm2GmPingPong(dstPtr, srcPtr, sliceBytes, ub0, ub1, isWindowBoundary);
#endif
                if (round > cfg.warmupRounds) {
                    totalSentBytes += sliceBytes;
                }
            }

            // 每个参与核独立写各自独占的 64B 接收 Flag 槽（零发端核间 SyncAll，收端 1 次 SIMD ReduceMin 聚合全员）
            if (isWindowBoundary && flow.sendFlagEnable != 0U) {
                const uint64_t coreFlagOffset =
                    flow.flagOffset + static_cast<uint64_t>(localCoreIdx) * kFlagSlotStrideBytes;
                EmitRoundFlagMte3(pipe, tokenUb, peerBase + coreFlagOffset, round);
            }
        }

        const uint64_t roundIssueCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (isPrimarySender && isWindowBoundary && round > cfg.warmupRounds && records != nullptr) {
            StoreTimestampRecordMte3(pipe, tsUb, records, recordCursor,
                static_cast<uint64_t>(round - cfg.warmupRounds),
                roundStartCycle, roundIssueCycle, 0U);
            ++recordCursor;
        }
    }

    if (isPrimarySender) {
        StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, totalSentBytes, 0U,
            firstSendCycle, 0U, firstTickTarget, lastTickTarget);
    }
}
