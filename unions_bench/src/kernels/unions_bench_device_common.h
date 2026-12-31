/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：提供 MEM 与 URMA 压测 kernel 复用的低时延设备侧原语：
 *   1. 单次跨步 MTE2 + SIMD ReduceMin<float> 批量接收 Flag 检测（零标量循环）；
 *   2. 可选 A5 SIMT（__simt_vf__）并行小包直写与并行 Flag 检测入口；
 *   3. 精细 HardEvent 同步封装与退避等待（避免 PipeBarrier<PIPE_ALL> 与 HBM 轮询风暴）。
 * 调用关系：由 unions_bench_mem_kernel.cpp 与 unions_bench_urma_kernel.cpp 包含调用。
 * 资源与生命周期：所有 UB Tensor 由调用方 TPipe 统一分配与持有，本头不分配 GM 资源。
 */
#ifndef TILEXR_UNIONS_BENCH_DEVICE_COMMON_H
#define TILEXR_UNIONS_BENCH_DEVICE_COMMON_H

#include "kernel_operator.h"
#include <tilexr/comm/args.h>
#include <tilexr/diagnostics/device/clock.h>
#include "../common/unions_bench_abi.h"

namespace TileXR {
namespace UnionsBench {

constexpr uint32_t kFlagBlockElementsFp32 = 8U; // 32B / sizeof(float) = 8
constexpr uint32_t kFlagBlockBytes = 32U;

// 从 __gm__ 显式读取 BenchRunConfig 到本地内存，规避 CCE 地址空间隐式拷贝构造限制
__attribute__((always_inline)) inline __aicore__ BenchRunConfig LoadBenchRunConfig(
    const __gm__ BenchRunConfig* src)
{
    BenchRunConfig c;
    c.magic = src->magic;
    c.abiVersion = src->abiVersion;
    c.backend = src->backend;
    c.pacingMode = src->pacingMode;
    c.rank = src->rank;
    c.rankSize = src->rankSize;
    c.totalBlocks = src->totalBlocks;
    c.warmupRounds = src->warmupRounds;
    c.measuredRounds = src->measuredRounds;
    c.windowRounds = src->windowRounds;
    c.sendFlowCount = src->sendFlowCount;
    c.recvFlowCount = src->recvFlowCount;
    c.recvCoreIdx = src->recvCoreIdx;
    c.useProfile = src->useProfile;
    c.simtThresholdBytes = src->simtThresholdBytes;
    c.flagPollBackoffCycles = src->flagPollBackoffCycles;
    c.useClockSync = src->useClockSync;
    c.periodNs = src->periodNs;
    c.guardNs = src->guardNs;
    c.magicBase = src->magicBase;
    c.flagBaseOffset = src->flagBaseOffset;
    c.tokenTableOffset = src->tokenTableOffset;
    c.maxWaitIterations = src->maxWaitIterations;
    c.clockModel.version = src->clockModel.version;
    c.clockModel.reserved = src->clockModel.reserved;
    c.clockModel.localAnchor = src->clockModel.localAnchor;
    c.clockModel.referenceAnchor = src->clockModel.referenceAnchor;
    c.clockModel.rateCorrectionQ32 = src->clockModel.rateCorrectionQ32;
    c.clockModel.cyclesPerSecond = src->clockModel.cyclesPerSecond;
    return c;
}

// 从 __gm__ 显式读取 SendFlowEntry 到本地内存
__attribute__((always_inline)) inline __aicore__ SendFlowEntry LoadSendFlowEntry(
    const __gm__ SendFlowEntry* src)
{
    SendFlowEntry f;
    f.dstRank = src->dstRank;
    f.tier = src->tier;
    f.role = src->role;
    f.planeTag = src->planeTag;
    f.coreBegin = src->coreBegin;
    f.coreCount = src->coreCount;
    f.qpBegin = src->qpBegin;
    f.qpCount = src->qpCount;
    f.inflightDepth = src->inflightDepth;
    f.batchDoorbell = src->batchDoorbell;
    f.localRegion = src->localRegion;
    f.remoteRegion = src->remoteRegion;
    f.srcOffset = src->srcOffset;
    f.dstOffset = src->dstOffset;
    f.msgBytes = src->msgBytes;
    f.wqeBytes = src->wqeBytes;
    f.flagOffset = src->flagOffset;
    f.recvSlotIndex = src->recvSlotIndex;
    f.sendFlagEnable = src->sendFlagEnable;
    return f;
}

template <AscendC::HardEvent event>
__attribute__((always_inline)) inline __aicore__ void SyncEvent(AscendC::TPipe& pipe)
{
    const auto eventId = pipe.FetchEventID(event);
    AscendC::SetFlag<event>(eventId);
    AscendC::WaitFlag<event>(eventId);
}

// 轻量片上退避，防止 uncached HBM 轮询风暴挤占同机 FM 访存带宽
__attribute__((always_inline)) inline __aicore__ void BackoffCycles(uint32_t cycles)
{
    if (cycles == 0U) {
        return;
    }
    const uint64_t start = static_cast<uint64_t>(AscendC::GetSystemCycle());
    while (static_cast<uint64_t>(AscendC::GetSystemCycle()) - start < static_cast<uint64_t>(cycles)) {
    }
}

// SIMD 批量清零 UB 区域（避免标量 for 循环逐 word 清零）
__attribute__((always_inline)) inline __aicore__ void SimdZeroUbU32(
    const AscendC::LocalTensor<uint32_t>& ubTensor, uint32_t wordCount)
{
    AscendC::Duplicate<uint32_t>(ubTensor, 0U, static_cast<int32_t>(wordCount));
}

// SIMD 构造 32B 重复 float 轮次令牌并通过 MTE3 写入远端 64B 对齐槽头部
__attribute__((always_inline)) inline __aicore__ void EmitRoundFlagMte3(
    AscendC::TPipe& pipe,
    const AscendC::LocalTensor<float>& tokenUb,
    __gm__ uint8_t* remoteFlagSlot,
    uint32_t roundSeq)
{
    const float tokenVal = static_cast<float>(roundSeq);
    AscendC::Duplicate<float>(tokenUb, tokenVal, static_cast<int32_t>(kFlagBlockElementsFp32));
    SyncEvent<AscendC::HardEvent::V_MTE3>(pipe);

    AscendC::GlobalTensor<float> dstGm;
    dstGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(remoteFlagSlot), kFlagBlockElementsFp32);
    AscendC::DataCopy(dstGm, tokenUb, kFlagBlockElementsFp32);
    SyncEvent<AscendC::HardEvent::MTE3_V>(pipe);
}

#if defined(TILEXR_UNIONS_ENABLE_SIMT) && TILEXR_UNIONS_ENABLE_SIMT == 1
// A5 SIMT 合并直写小包（每线程负责 1 个 64-bit 字，消除小包场景 MTE2/UB/MTE3 流水建立开销）
__simt_vf__ __aicore__ inline void SimtCoalescedCopyU64Vf(
    __gm__ uint64_t* dst, const __gm__ uint64_t* src, uint64_t wordCount)
{
    const uint32_t tid = AscendC::Simt::GetThreadIdx<0>();
    const uint32_t stride = AscendC::Simt::GetThreadNum<0>();
    for (uint64_t idx = static_cast<uint64_t>(tid); idx < wordCount; idx += static_cast<uint64_t>(stride)) {
        dst[idx] = src[idx];
    }
}

// A5 SIMT 并行扫描多 peer 接收槽，检查所有槽是否均已达到 expectedToken
__simt_vf__ __aicore__ inline void SimtCheckFlagsVf(
    const __gm__ float* flagBase, uint32_t slotCount, float expectedToken,
    __ubuf__ uint32_t* perThreadMissUb)
{
    const uint32_t tid = AscendC::Simt::GetThreadIdx<0>();
    const uint32_t stride = AscendC::Simt::GetThreadNum<0>();
    uint32_t miss = 0U;
    // 每槽步长 64B = 16 个 float
    for (uint32_t s = tid; s < slotCount; s += stride) {
        if (flagBase[static_cast<uint64_t>(s) * 16U] < expectedToken) {
            miss = 1U;
        }
    }
    perThreadMissUb[tid] = miss;
}
#endif

// 零标量循环多 peer 收端完成检测：
// 1 次跨步 MTE2 DataCopy 将全部 recvFlowCount 个 64B 槽头部（各 32B）紧密搬入 UB，
// 再由 1 次 SIMD ReduceMin<float> 在硬件向量单元求出全员最小轮次号，完全消除逐 rank 标量轮询与 MTE2_S 停顿。
__attribute__((always_inline)) inline __aicore__ bool WaitAllRecvFlagsSimd(
    AscendC::TPipe& pipe,
    __gm__ uint8_t* localFlagBase,
    uint32_t recvFlowCount,
    uint32_t expectedRoundSeq,
    uint32_t backoffCycles,
    uint64_t maxWaitIterations,
    const AscendC::LocalTensor<float>& flagUb,
    const AscendC::LocalTensor<float>& reduceOutUb,
    const AscendC::LocalTensor<float>& reduceWorkUb)
{
    if (recvFlowCount == 0U) {
        return true;
    }

    const float expectedVal = static_cast<float>(expectedRoundSeq);
    const uint32_t totalFloats = recvFlowCount * kFlagBlockElementsFp32;

    AscendC::GlobalTensor<float> flagGm;
    flagGm.SetGlobalBuffer(
        reinterpret_cast<__gm__ float*>(localFlagBase),
        static_cast<uint64_t>(recvFlowCount) * (kFlagSlotStrideBytes / sizeof(float)));

    // blockCount=recvFlowCount, blockLen=1(32B), srcStride=1(跳过后32B实现64B步长), dstStride=0(UB紧密排布)
    AscendC::DataCopyParams gatherParams;
    gatherParams.blockCount = static_cast<uint16_t>(recvFlowCount);
    gatherParams.blockLen = 1U;
    gatherParams.srcStride = 1U;
    gatherParams.dstStride = 0U;

    for (uint64_t iter = 0U; iter < maxWaitIterations; ++iter) {
        AscendC::DataCopy(flagUb, flagGm, gatherParams);
        SyncEvent<AscendC::HardEvent::MTE2_V>(pipe);

        AscendC::ReduceMin<float>(
            reduceOutUb, flagUb, reduceWorkUb, static_cast<int32_t>(totalFloats), false);
        SyncEvent<AscendC::HardEvent::V_S>(pipe);

        const float minObserved = reduceOutUb.GetValue(0);
        if (minObserved >= expectedVal) {
            return true;
        }
        BackoffCycles(backoffCycles);
    }
    return false;
}

// 写入单条 32B 时间戳记录（经 UB -> MTE3 写回，避免标量写 GM 缓存一致性问题）
__attribute__((always_inline)) inline __aicore__ void StoreTimestampRecordMte3(
    AscendC::TPipe& pipe,
    const AscendC::LocalTensor<uint64_t>& tsUb,
    __gm__ RoundTimestampRecord* recordsGm,
    uint32_t recordIndex,
    uint64_t roundId,
    uint64_t sendStartCycle,
    uint64_t sendIssueCycle,
    uint64_t recvDoneCycle)
{
    tsUb.SetValue(0U, roundId);
    tsUb.SetValue(1U, sendStartCycle);
    tsUb.SetValue(2U, sendIssueCycle);
    tsUb.SetValue(3U, recvDoneCycle);
    SyncEvent<AscendC::HardEvent::S_MTE3>(pipe);

    AscendC::GlobalTensor<uint64_t> dstGm;
    dstGm.SetGlobalBuffer(
        reinterpret_cast<__gm__ uint64_t*>(recordsGm + recordIndex), 4U);
    AscendC::DataCopy(dstGm, tsUb, 4U);
    SyncEvent<AscendC::HardEvent::MTE3_S>(pipe);
}

// 写入 128B 状态摘要块
__attribute__((always_inline)) inline __aicore__ void StoreStatusBlockMte3(
    AscendC::TPipe& pipe,
    const AscendC::LocalTensor<uint64_t>& statusUb,
    __gm__ BenchStatusBlock* statusGm,
    uint32_t statusCode,
    uint32_t completedRounds,
    uint32_t failedCore,
    uint32_t failedFlow,
    uint64_t detailCode,
    uint64_t totalSentBytes,
    uint64_t totalRecvBytes,
    uint64_t firstSendCycle,
    uint64_t lastRecvCycle,
    int64_t firstTickTarget,
    int64_t lastTickTarget)
{
    SimdZeroUbU32(statusUb.ReinterpretCast<uint32_t>(), sizeof(BenchStatusBlock) / sizeof(uint32_t));
    SyncEvent<AscendC::HardEvent::V_S>(pipe);

    statusUb.SetValue(0U, kBenchMagic);
    statusUb.SetValue(1U, static_cast<uint64_t>(statusCode) |
        (static_cast<uint64_t>(completedRounds) << 32U));
    statusUb.SetValue(2U, static_cast<uint64_t>(failedCore) |
        (static_cast<uint64_t>(failedFlow) << 32U));
    statusUb.SetValue(3U, detailCode);
    statusUb.SetValue(4U, totalSentBytes);
    statusUb.SetValue(5U, totalRecvBytes);
    statusUb.SetValue(6U, firstSendCycle);
    statusUb.SetValue(7U, lastRecvCycle);
    statusUb.SetValue(8U, static_cast<uint64_t>(firstTickTarget));
    statusUb.SetValue(9U, static_cast<uint64_t>(lastTickTarget));
    SyncEvent<AscendC::HardEvent::S_MTE3>(pipe);

    AscendC::GlobalTensor<uint64_t> dstGm;
    dstGm.SetGlobalBuffer(
        reinterpret_cast<__gm__ uint64_t*>(statusGm),
        sizeof(BenchStatusBlock) / sizeof(uint64_t));
    AscendC::DataCopy(dstGm, statusUb, sizeof(BenchStatusBlock) / sizeof(uint64_t));
    SyncEvent<AscendC::HardEvent::MTE3_S>(pipe);
}

} // namespace UnionsBench
} // namespace TileXR

#endif // TILEXR_UNIONS_BENCH_DEVICE_COMMON_H
