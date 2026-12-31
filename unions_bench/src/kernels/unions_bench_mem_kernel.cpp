/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：A5 Pod MEM 后端低时延压测纯 AICore kernel。
 *   - 连续中大包及多 peer 扇出走 4-Buffer（44 KiB × 4 = 176 KiB）跨 peer / 跨轮次常驻流水，
 *     轮转 EVENT_ID0..3，消除 peer 间与轮次间双缓冲排空空泡，仅在窗口边界发 Tail Flag 前插 1 次 MTE3_S；
 *   - 小包/离散流支持开启 A5 SIMT（TILEXR_UNIONS_ENABLE_SIMT=1）多线程合并直写；
 *   - 核间静态分工，测量窗口内零 Host 同步、零全核 SyncAll；
 *   - 接收专用核通过单次跨步 MTE2 + SIMD ReduceMin<float> 批量检测全部 peer 的 Tail Flag，
 *     并在 ALIGNED_BURST 下同步记录每轮齐射起始刻度与完成刻度，支持纯收端（K-to-1）精确计时。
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

// 4-Buffer 常驻流水环：单块 44 KiB，四块 176 KiB（严格低于 190 KiB UB 红线），跨 peer 与跨轮次零排空
constexpr uint32_t kMemNumBufs = 4U;
constexpr uint32_t kMemTileBytes = 44U * 1024U;
constexpr uint32_t kMemCopyUnitBytes = 32U;

struct PendingMemChunk {
    __gm__ uint8_t* dstPtr;
    uint32_t alignedBytes;
};

__attribute__((always_inline)) inline __aicore__ void WaitMte3Mte2Slot(uint32_t slot)
{
    if (slot == 0U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    } else if (slot == 1U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    } else if (slot == 2U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
    } else {
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
    }
}

__attribute__((always_inline)) inline __aicore__ void SetMte2Mte3Slot(uint32_t slot)
{
    if (slot == 0U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
    } else if (slot == 1U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
    } else if (slot == 2U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID2);
    } else {
        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID3);
    }
}

__attribute__((always_inline)) inline __aicore__ void WaitMte2Mte3Slot(uint32_t slot)
{
    if (slot == 0U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
    } else if (slot == 1U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
    } else if (slot == 2U) {
        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID2);
    } else {
        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID3);
    }
}

__attribute__((always_inline)) inline __aicore__ void SetMte3Mte2Slot(uint32_t slot)
{
    if (slot == 0U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    } else if (slot == 1U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    } else if (slot == 2U) {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
    } else {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
    }
}

struct PersistentMemRing {
    PendingMemChunk pending[kMemNumBufs];
    uint64_t issued;
    uint64_t drained;

    __attribute__((always_inline)) inline __aicore__ void Init()
    {
        issued = 0U;
        drained = 0U;
    }

    __attribute__((always_inline)) inline __aicore__ void EmitOneMte3(
        const AscendC::LocalTensor<uint8_t>& ubBase)
    {
        const uint32_t outSlot = static_cast<uint32_t>(drained & (kMemNumBufs - 1U));
        WaitMte2Mte3Slot(outSlot);
        AscendC::GlobalTensor<uint8_t> dstGm;
        dstGm.SetGlobalBuffer(pending[outSlot].dstPtr, pending[outSlot].alignedBytes);
        AscendC::DataCopy(dstGm, ubBase[outSlot * kMemTileBytes], pending[outSlot].alignedBytes);
        SetMte3Mte2Slot(outSlot);
        ++drained;
    }

    // 将一段 GM->GM 搬运无缝塞入 4-Buffer 常驻流水环，跨 peer、跨轮次不排空
    __attribute__((always_inline)) inline __aicore__ void EnqueueCopy(
        __gm__ uint8_t* dstPtr,
        __gm__ uint8_t* srcPtr,
        uint64_t bytes,
        const AscendC::LocalTensor<uint8_t>& ubBase)
    {
        uint64_t off = 0U;
        while (off < bytes) {
            const uint64_t rem = bytes - off;
            const uint32_t curBytes = rem < kMemTileBytes ? static_cast<uint32_t>(rem) : kMemTileBytes;
            const uint32_t curAligned = (curBytes + kMemCopyUnitBytes - 1U) / kMemCopyUnitBytes * kMemCopyUnitBytes;

            const uint32_t inSlot = static_cast<uint32_t>(issued & (kMemNumBufs - 1U));
            if (issued >= kMemNumBufs) {
                WaitMte3Mte2Slot(inSlot);
            }
            AscendC::GlobalTensor<uint8_t> srcGm;
            srcGm.SetGlobalBuffer(srcPtr + off, curAligned);
            AscendC::DataCopy(ubBase[inSlot * kMemTileBytes], srcGm, curAligned);
            SetMte2Mte3Slot(inSlot);

            pending[inSlot].dstPtr = dstPtr + off;
            pending[inSlot].alignedBytes = curAligned;
            ++issued;

            // 保持 MTE2 领先 MTE3 至少 2 块（覆盖多 peer 小包与跨柜高 RTT 流水深度）
            if (issued - drained >= 2U) {
                EmitOneMte3(ubBase);
            }
            off += curBytes;
        }
    }

    // 仅在窗口边界发 Tail Flag 或全轮结束时把尚未发起的末块推入 MTE3（保留已发出的槽位信号供后续轮次复用）
    __attribute__((always_inline)) inline __aicore__ void FlushPendingToMte3(
        const AscendC::LocalTensor<uint8_t>& ubBase,
        bool syncMte3ToScalar)
    {
        while (drained < issued) {
            EmitOneMte3(ubBase);
        }
        if (syncMte3ToScalar && drained > 0U) {
            AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID4);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID4);
        }
    }

    // 全核退出前清理挂起的 MTE3_MTE2 事件信号，保持硬件事件计数平衡
    __attribute__((always_inline)) inline __aicore__ void FinalizeEvents(
        const AscendC::LocalTensor<uint8_t>& ubBase)
    {
        FlushPendingToMte3(ubBase, true);
        const uint64_t live = drained < kMemNumBufs ? drained : kMemNumBufs;
        for (uint64_t i = 0U; i < live; ++i) {
            const uint32_t slot = static_cast<uint32_t>((drained - live + i) & (kMemNumBufs - 1U));
            WaitMte3Mte2Slot(slot);
        }
    }
};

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

    // 接收专用核：1 次跨步 MTE2 + SIMD ReduceMin<float> 批量检测全部 peer 的 Tail Flag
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
        uint64_t warmupDoneCycle = 0U;
        uint64_t lastRecvCycle = 0U;
        uint32_t completedWindows = 0U;
        const uint32_t measuredWindows = cfg.measuredRounds / cfg.windowRounds;

        for (uint32_t round = cfg.windowRounds; round <= totalRounds; round += cfg.windowRounds) {
            uint64_t burstStartCycle = 0U;
            if (cfg.pacingMode == kPacingAlignedBurst && cfg.useClockSync != 0U) {
                int64_t targetTick = 0;
                const int clkRet = TileXRClockSleepUntilTick(
                    cfg.clockModel, cfg.periodNs, cfg.guardNs, targetTick);
                if (clkRet != TILEXR_SUCCESS) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrClockFailed,
                        completedWindows, blockIdx, 0U, static_cast<uint64_t>(clkRet),
                        0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
                    return;
                }
                burstStartCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
            }

            const bool ok = WaitAllRecvFlagsSimd(
                pipe, localFlagBase, cfg.recvFlowCount, round,
                cfg.flagPollBackoffCycles, cfg.maxWaitIterations,
                flagUb, reduceOutUb, reduceWorkUb);
            if (!ok) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrRecvTimeout,
                    completedWindows, blockIdx, 0U, round, 0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
                return;
            }
            const uint64_t doneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
            lastRecvCycle = doneCycle;
            ++completedWindows;

            if (round == cfg.warmupRounds) {
                warmupDoneCycle = doneCycle;
            }

            if (round > cfg.warmupRounds && records != nullptr) {
                StoreTimestampRecordMte3(pipe, tsUb, records,
                    measuredWindows + recordCursor,
                    static_cast<uint64_t>(round - cfg.warmupRounds),
                    burstStartCycle, 0U, doneCycle);
                ++recordCursor;
            }
        }

        StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
        return;
    }

    // 发送核：4-Buffer 常驻 UB 环（176 KiB），预解码本核负责的流到本地寄存器数组，消除热循环 GM 读流表
    AscendC::TBuf<AscendC::QuePosition::VECCALC> copyBuf;
    pipe.InitBuffer(copyBuf, kMemNumBufs * kMemTileBytes);
    auto ubBase = copyBuf.Get<uint8_t>();

    struct LocalMemFlow {
        __gm__ uint8_t* srcPtr;
        __gm__ uint8_t* dstPtr;
        __gm__ uint8_t* flagPtr;
        uint64_t sliceBytes;
        uint32_t sendFlagEnable;
    };

    constexpr uint32_t kMaxLocalMemFlows = 128U;
    LocalMemFlow myFlows[kMaxLocalMemFlows];
    uint32_t myFlowCount = 0U;
    for (uint32_t f = 0U; f < cfg.sendFlowCount && myFlowCount < kMaxLocalMemFlows; ++f) {
        const SendFlowEntry flow = LoadSendFlowEntry(sendFlows + f);
        if (blockIdx < flow.coreBegin || blockIdx >= flow.coreBegin + flow.coreCount) {
            continue;
        }
        if (flow.dstRank < 0 || flow.dstRank >= args->rankSize) {
            if (blockIdx == sendFlows[0].coreBegin) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrOutOfRange,
                    0U, blockIdx, f, static_cast<uint64_t>(flow.dstRank),
                    0U, 0U, 0U, 0U, 0, 0);
            }
            return;
        }
        __gm__ uint8_t* peerBase = args->peerMems[flow.dstRank];
        if (peerBase == nullptr) {
            if (blockIdx == sendFlows[0].coreBegin) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPeerMemNull,
                    0U, blockIdx, f, static_cast<uint64_t>(flow.dstRank),
                    0U, 0U, 0U, 0U, 0, 0);
            }
            return;
        }
        const uint32_t localCoreIdx = blockIdx - flow.coreBegin;
        uint64_t sliceOff = 0U;
        uint64_t sliceBytes = 0U;
        SliceFlowForCore(flow.msgBytes, localCoreIdx, flow.coreCount, sliceOff, sliceBytes);

        LocalMemFlow& lf = myFlows[myFlowCount++];
        lf.srcPtr = (cfg.backend == kBackendMemMteWrite)
            ? (localPeerMem + flow.srcOffset + sliceOff)
            : (peerBase + flow.srcOffset + sliceOff);
        lf.dstPtr = (cfg.backend == kBackendMemMteWrite)
            ? (peerBase + flow.dstOffset + sliceOff)
            : (localPeerMem + flow.dstOffset + sliceOff);
        lf.flagPtr = peerBase + flow.flagOffset + static_cast<uint64_t>(localCoreIdx) * kFlagSlotStrideBytes;
        lf.sliceBytes = sliceBytes;
        lf.sendFlagEnable = flow.sendFlagEnable;
    }

    if (myFlowCount == 0U) {
        if (blockIdx == 0U && cfg.recvFlowCount == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
                cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    PersistentMemRing ring;
    ring.Init();

    uint64_t totalSentBytes = 0U;
    uint64_t firstSendCycle = 0U;
    int64_t firstTickTarget = 0;
    int64_t lastTickTarget = 0;
    uint32_t recordCursor = 0U;
    const bool isPrimarySender = (blockIdx == sendFlows[0].coreBegin);

    for (uint32_t round = 1U; round <= totalRounds; ++round) {
        if (cfg.pacingMode == kPacingAlignedBurst && cfg.useClockSync != 0U) {
            int64_t targetTick = 0;
            const int clkRet = TileXRClockSleepUntilTick(
                cfg.clockModel, cfg.periodNs, cfg.guardNs, targetTick);
            if (clkRet != TILEXR_SUCCESS) {
                ring.FinalizeEvents(ubBase);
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
        bool anyFlagToSend = false;

        for (uint32_t idx = 0U; idx < myFlowCount; ++idx) {
            const LocalMemFlow& lf = myFlows[idx];
            if (lf.sliceBytes > 0U) {
#if defined(TILEXR_UNIONS_ENABLE_SIMT) && TILEXR_UNIONS_ENABLE_SIMT == 1
                if (cfg.simtThresholdBytes > 0U && lf.sliceBytes <= cfg.simtThresholdBytes &&
                    (lf.sliceBytes % sizeof(uint64_t)) == 0U) {
                    AscendC::Simt::VF_CALL<SimtCoalescedCopyU64Vf>(
                        AscendC::Simt::Dim3{256U, 1U, 1U},
                        reinterpret_cast<__gm__ uint64_t*>(lf.dstPtr),
                        reinterpret_cast<const __gm__ uint64_t*>(lf.srcPtr),
                        lf.sliceBytes / sizeof(uint64_t));
                } else {
                    ring.EnqueueCopy(lf.dstPtr, lf.srcPtr, lf.sliceBytes, ubBase);
                }
#else
                ring.EnqueueCopy(lf.dstPtr, lf.srcPtr, lf.sliceBytes, ubBase);
#endif
                if (round > cfg.warmupRounds) {
                    totalSentBytes += lf.sliceBytes;
                }
            }
            if (lf.sendFlagEnable != 0U) {
                anyFlagToSend = true;
            }
        }

        // 仅在窗口边界一次性推进末块 + 单次 MTE3_S + 批量连发本核所有 peer 的 Tail Flag（仅 1 次 Duplicate + V_MTE3）
        if (isWindowBoundary && anyFlagToSend) {
            ring.FlushPendingToMte3(ubBase, true);

            const float tokenVal = static_cast<float>(round);
            AscendC::Duplicate<float>(tokenUb, tokenVal, static_cast<int32_t>(kFlagBlockElementsFp32));
            SyncEvent<AscendC::HardEvent::V_MTE3>(pipe);

            for (uint32_t idx = 0U; idx < myFlowCount; ++idx) {
                if (myFlows[idx].sendFlagEnable != 0U) {
                    AscendC::GlobalTensor<float> flagGm;
                    flagGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(myFlows[idx].flagPtr), kFlagBlockElementsFp32);
                    AscendC::DataCopy(flagGm, tokenUb, kFlagBlockElementsFp32);
                }
            }
            SyncEvent<AscendC::HardEvent::MTE3_V>(pipe);
        }

        const uint64_t roundIssueCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (isPrimarySender && isWindowBoundary && round > cfg.warmupRounds && records != nullptr) {
            StoreTimestampRecordMte3(pipe, tsUb, records, recordCursor,
                static_cast<uint64_t>(round - cfg.warmupRounds),
                roundStartCycle, roundIssueCycle, 0U);
            ++recordCursor;
        }
    }

    ring.FinalizeEvents(ubBase);

    if (isPrimarySender) {
        StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, totalSentBytes, 0U,
            firstSendCycle, 0U, firstTickTarget, lastTickTarget);
    }
}
