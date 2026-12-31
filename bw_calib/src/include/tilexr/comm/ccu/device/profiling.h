/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：封装 AIV 对 CCU 映射 XN/CKE 寄存器的绕缓存读写，并在启用 TILEXR_ENABLE_PROFILING 时于片上累加交互耗时。
 * 调用关系：AIV 通信 kernel 在窗口内调用本文件方法读写 XN/CKE，窗口结束后经 DirectWriter 一次性提交到 GM。
 * 资源与生命周期：只操作调用方已映射的寄存器地址与 Host 分配的 DeviceView，不分配或释放任何内存。
 */

#ifndef TILEXR_COMM_CCU_DEVICE_PROFILING_H
#define TILEXR_COMM_CCU_DEVICE_PROFILING_H

#include "tilexr/comm/ccu/profiling.h"
#include "tilexr/profiling/device/direct_writer.h"

namespace TileXR { namespace CcuProfiling {

using RegAddress = TileXR::Profiling::Detail::DeviceArgsAddress;

namespace Detail {

#if defined(TILEXR_PROFILING_TEST_KERNEL_OPERATOR_H)
// 仅供无硬件 CPU 协议测试模拟 CKE 轮询状态转移；生产 AICore 编译不走此分支。
using CpuRegReadHook = uint64_t (*)(RegAddress addr, bool fastPoll);
inline CpuRegReadHook& GetCpuRegReadHook()
{
    static CpuRegReadHook hook = nullptr;
    return hook;
}

TILEXR_PROFILE_DEVICE uint64_t ReadCycleCounter()
{
    return static_cast<uint64_t>(AscendC::GetSystemCycle());
}

TILEXR_PROFILE_DEVICE void WriteRegSync(RegAddress addr, uint64_t value)
{
    *reinterpret_cast<uint64_t*>(addr) = value;
}

TILEXR_PROFILE_DEVICE void BeginRegPipeline() {}

TILEXR_PROFILE_DEVICE void WriteRegPipelined(RegAddress addr, uint64_t value)
{
    *reinterpret_cast<uint64_t*>(addr) = value;
}

TILEXR_PROFILE_DEVICE void FlushRegPipeline() {}

TILEXR_PROFILE_DEVICE uint64_t ReadRegSync(RegAddress addr, bool fastPoll)
{
    CpuRegReadHook hook = GetCpuRegReadHook();
    if (hook != nullptr) {
        return hook(addr, fastPoll);
    }
    return *reinterpret_cast<const uint64_t*>(addr);
}

TILEXR_PROFILE_DEVICE uint64_t ReadRegSyncWithBackoff(RegAddress addr, uint32_t backoffNops)
{
    return ReadRegSync(addr, backoffNops == 0U);
}

#elif TILEXR_PROFILE_AICORE

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"

TILEXR_PROFILE_DEVICE uint64_t ReadCycleCounter()
{
    return static_cast<uint64_t>(AscendC::GetSystemCycle());
}

TILEXR_PROFILE_DEVICE void WriteRegSync(RegAddress addr, uint64_t value)
{
    AscendC::Barrier();
    AscendC::WriteGmByPassDCache(reinterpret_cast<__gm__ uint64_t*>(addr), value);
    AscendC::DataSyncBarrier<AscendC::MemDsbT::ALL>();
}

TILEXR_PROFILE_DEVICE void BeginRegPipeline()
{
    AscendC::Barrier();
}

TILEXR_PROFILE_DEVICE void WriteRegPipelined(RegAddress addr, uint64_t value)
{
    AscendC::WriteGmByPassDCache(reinterpret_cast<__gm__ uint64_t*>(addr), value);
}

TILEXR_PROFILE_DEVICE void FlushRegPipeline()
{
    AscendC::Barrier();
    AscendC::DataSyncBarrier<AscendC::MemDsbT::ALL>();
}

TILEXR_PROFILE_DEVICE void BackoffNops(uint32_t backoffNops)
{
    uint32_t rem = backoffNops;
    while (rem >= 800U) {
        AscendC::Nop<800>();
        rem -= 800U;
    }
    while (rem >= 64U) {
        AscendC::Nop<64>();
        rem -= 64U;
    }
    while (rem >= 16U) {
        AscendC::Nop<16>();
        rem -= 16U;
    }
}

TILEXR_PROFILE_DEVICE uint64_t ReadRegSyncWithBackoff(RegAddress addr, uint32_t backoffNops)
{
    AscendC::Barrier();
    if (backoffNops > 0U) {
        BackoffNops(backoffNops);
    }
    const uint64_t value =
        AscendC::ReadGmByPassDCache(reinterpret_cast<__gm__ uint64_t*>(addr));
    AscendC::DataSyncBarrier<AscendC::MemDsbT::ALL>();
    return value;
}

TILEXR_PROFILE_DEVICE uint64_t ReadRegSync(RegAddress addr, bool fastPoll)
{
    return ReadRegSyncWithBackoff(addr, fastPoll ? 0U : 800U);
}

#pragma GCC diagnostic pop

#else

TILEXR_PROFILE_DEVICE uint64_t ReadCycleCounter() { return 0U; }
TILEXR_PROFILE_DEVICE void BeginRegPipeline() {}
TILEXR_PROFILE_DEVICE void WriteRegSync(RegAddress, uint64_t) {}
TILEXR_PROFILE_DEVICE void WriteRegPipelined(RegAddress, uint64_t) {}
TILEXR_PROFILE_DEVICE void FlushRegPipeline() {}
TILEXR_PROFILE_DEVICE uint64_t ReadRegSync(RegAddress, bool) { return 0U; }
TILEXR_PROFILE_DEVICE uint64_t ReadRegSyncWithBackoff(RegAddress, uint32_t) { return 0U; }

#endif

} // namespace Detail

class CcuShadowProfiler {
public:
    // 控制轮询热循环内是否逐次记录单次 MMIO 读延迟与最大间隔；高频小包压测可置 false 降低打点侵入。
    TILEXR_PROFILE_DEVICE void SetDetailedPollStats(bool enabled)
    {
#if TILEXR_PROFILE_ACTIVE
        detailedPollStats_ = enabled;
#else
        (void)enabled;
#endif
    }

    TILEXR_PROFILE_DEVICE void BeginWindow()
    {
#if TILEXR_PROFILE_ACTIVE
        const uint64_t now = Detail::ReadCycleCounter();
        windowBegin_ = now;
        windowEnd_ = now;
        firstCommitBegin_ = now;
        firstCommitEnd_ = now;
        tailDrainBegin_ = now;
        tailDrainPendingStart_ = now;
        doneLastNegBegin_ = now;
        doneObservedEnd_ = now;
        latestSectionEnd_ = now;
        batchBegin_ = 0U;
        xnPublishCycles_ = 0U;
        commitCycles_ = 0U;
        residualCreditWaitCycles_ = 0U;
        tailDrainCycles_ = 0U;
        pollReadTotalCycles_ = 0U;
        maxPollReadCycles_ = 0U;
        maxPollGapCycles_ = 0U;
        xnWriteCount_ = 0U;
        commitCount_ = 0U;
        creditWaitCount_ = 0U;
        pollReadCount_ = 0U;
        hasFirstCommit_ = false;
        hasTailDrainAnchor_ = false;
        tailDrainPending_ = false;
        hasDoneObserved_ = false;
        trackedPathCount_ = 0U;
        for (uint32_t p = 0U; p < CCU_PROFILE_MAX_PATHS; ++p) {
            pathDoneEnd_[p] = 0U;
            pathCreditSkewCycles_[p] = 0U;
            pathObserved_[p] = false;
        }
        windowActive_ = true;
#endif
    }

    TILEXR_PROFILE_DEVICE void WriteXnSync(RegAddress addr, uint64_t value)
    {
#if TILEXR_PROFILE_ACTIVE
        const uint64_t t0 = Detail::ReadCycleCounter();
        Detail::WriteRegSync(addr, value);
        const uint64_t t1 = Detail::ReadCycleCounter();
        if (windowActive_) {
            xnPublishCycles_ += (t1 - t0);
            ++xnWriteCount_;
            AdvanceSectionEnd(t1);
        }
#else
        Detail::WriteRegSync(addr, value);
#endif
    }

    TILEXR_PROFILE_DEVICE void WriteXnBatchBegin()
    {
        Detail::BeginRegPipeline();
#if TILEXR_PROFILE_ACTIVE
        if (windowActive_) {
            batchBegin_ = Detail::ReadCycleCounter();
        }
#endif
    }

    TILEXR_PROFILE_DEVICE void WriteXnPipelined(RegAddress addr, uint64_t value)
    {
        Detail::WriteRegPipelined(addr, value);
    }

    TILEXR_PROFILE_DEVICE void WriteXnBatchEnd(uint64_t count)
    {
        Detail::FlushRegPipeline();
#if TILEXR_PROFILE_ACTIVE
        const uint64_t t1 = Detail::ReadCycleCounter();
        if (windowActive_) {
            xnPublishCycles_ += (t1 - batchBegin_);
            xnWriteCount_ += count;
            AdvanceSectionEnd(t1);
        }
#else
        (void)count;
#endif
    }

    TILEXR_PROFILE_DEVICE void ClearCke(RegAddress ckeAddr, uint64_t clearValue = 0U)
    {
        Detail::WriteRegSync(ckeAddr, clearValue);
    }

    TILEXR_PROFILE_DEVICE void CommitCke(RegAddress commitAddr, uint64_t mask)
    {
#if TILEXR_PROFILE_ACTIVE
        const uint64_t t0 = Detail::ReadCycleCounter();
        Detail::WriteRegSync(commitAddr, mask);
        const uint64_t t1 = Detail::ReadCycleCounter();
        if (windowActive_) {
            if (!hasFirstCommit_) {
                firstCommitBegin_ = t0;
                firstCommitEnd_ = t1;
                hasFirstCommit_ = true;
            }
            commitCycles_ += (t1 - t0);
            ++commitCount_;
            AdvanceSectionEnd(t1);
        }
#else
        Detail::WriteRegSync(commitAddr, mask);
#endif
    }

    // 测量下一批 XN 已就绪后等待 CCU 归还上一批信用的净残余阻塞时间；多核并发轮询可指定 backoffNops 抑制片上轮询风暴。
    TILEXR_PROFILE_DEVICE bool WaitCreditCke(
        RegAddress ackAddr,
        uint64_t mask,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
#if TILEXR_PROFILE_ACTIVE
        const uint64_t waitStart = Detail::ReadCycleCounter();
        uint64_t prevReadEnd = waitStart;
        bool matched = false;
        for (;;) {
            if (detailedPollStats_) {
                const uint64_t r0 = Detail::ReadCycleCounter();
                const uint64_t val = Detail::ReadRegSyncWithBackoff(ackAddr, effBackoff);
                const uint64_t r1 = Detail::ReadCycleCounter();
                RecordPollReadSample(r0, r1, prevReadEnd);
                prevReadEnd = r1;
                if ((val & mask) == mask) {
                    matched = true;
                    break;
                }
                if (r1 - waitStart >= timeoutCycles) {
                    break;
                }
            } else {
                const uint64_t val = Detail::ReadRegSyncWithBackoff(ackAddr, effBackoff);
                if (windowActive_) {
                    ++pollReadCount_;
                }
                if ((val & mask) == mask) {
                    matched = true;
                    prevReadEnd = Detail::ReadCycleCounter();
                    break;
                }
                prevReadEnd = Detail::ReadCycleCounter();
                if (prevReadEnd - waitStart >= timeoutCycles) {
                    break;
                }
            }
        }
        if (windowActive_) {
            residualCreditWaitCycles_ += (prevReadEnd - waitStart);
            ++creditWaitCount_;
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t waitStart = Detail::ReadCycleCounter();
        for (;;) {
            if ((Detail::ReadRegSyncWithBackoff(ackAddr, effBackoff) & mask) == mask) {
                return true;
            }
            if (Detail::ReadCycleCounter() - waitStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    // 帧间多方向信用等待：单次读取同一 CKE，既统计 AIV 残余信用等待，又累加每条快路比最慢路提前就绪的帧间空等偏斜周期。
    TILEXR_PROFILE_DEVICE bool WaitMultiPathCreditCke(
        RegAddress ackAddr,
        const uint64_t* pathMasks,
        uint32_t pathCount,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        if (pathMasks == nullptr || pathCount == 0U || pathCount > CCU_PROFILE_MAX_PATHS) {
            return false;
        }
        uint64_t combinedMask = 0U;
        for (uint32_t p = 0U; p < pathCount; ++p) {
            if (pathMasks[p] == 0U) {
                return false;
            }
            combinedMask |= pathMasks[p];
        }
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
#if TILEXR_PROFILE_ACTIVE
        const uint64_t waitStart = Detail::ReadCycleCounter();
        uint64_t prevReadEnd = waitStart;
        bool seen[CCU_PROFILE_MAX_PATHS] {};
        uint64_t firstReady[CCU_PROFILE_MAX_PATHS] {};
        if (windowActive_ && trackedPathCount_ < pathCount) {
            trackedPathCount_ = pathCount;
        }
        bool matched = false;
        for (;;) {
            const uint64_t r0 = detailedPollStats_ ? Detail::ReadCycleCounter() : 0U;
            const uint64_t val = Detail::ReadRegSyncWithBackoff(ackAddr, effBackoff);
            const uint64_t r1 = Detail::ReadCycleCounter();
            if (windowActive_) {
                if (detailedPollStats_) {
                    RecordPollReadSample(r0, r1, prevReadEnd);
                } else {
                    ++pollReadCount_;
                }
                for (uint32_t p = 0U; p < pathCount; ++p) {
                    if (!seen[p] && (val & pathMasks[p]) == pathMasks[p]) {
                        seen[p] = true;
                        firstReady[p] = r1;
                    }
                }
            }
            prevReadEnd = r1;
            if ((val & combinedMask) == combinedMask) {
                matched = true;
                break;
            }
            if (r1 - waitStart >= timeoutCycles) {
                break;
            }
        }
        if (windowActive_) {
            residualCreditWaitCycles_ += (prevReadEnd - waitStart);
            ++creditWaitCount_;
            if (matched) {
                for (uint32_t p = 0U; p < pathCount; ++p) {
                    if (seen[p] && prevReadEnd > firstReady[p]) {
                        pathCreditSkewCycles_[p] += (prevReadEnd - firstReady[p]);
                    }
                }
            }
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t waitStart = Detail::ReadCycleCounter();
        for (;;) {
            if ((Detail::ReadRegSyncWithBackoff(ackAddr, effBackoff) & combinedMask) == combinedMask) {
                return true;
            }
            if (Detail::ReadCycleCounter() - waitStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    // 帧间多独立 CKE 地址信用等待（如跨双 Die / 每 Mission 独立信用位）：对已就绪地址不再重复读取，
    // 既统计 AIV 残余信用等待，又累加每条快路比最慢路提前就绪的帧间空等偏斜周期（最多 8 路）。
    TILEXR_PROFILE_DEVICE bool WaitMultiAddressCreditCke(
        const RegAddress* ackAddrs,
        const uint64_t* pathMasks,
        uint32_t pathCount,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        if (ackAddrs == nullptr || pathMasks == nullptr ||
            pathCount == 0U || pathCount > CCU_PROFILE_MAX_PATHS) {
            return false;
        }
        for (uint32_t p = 0U; p < pathCount; ++p) {
            if (ackAddrs[p] == 0U || pathMasks[p] == 0U) {
                return false;
            }
        }
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
        uint32_t pendingMask = (1U << pathCount) - 1U;
#if TILEXR_PROFILE_ACTIVE
        const uint64_t waitStart = Detail::ReadCycleCounter();
        uint64_t prevReadEnd = waitStart;
        bool seen[CCU_PROFILE_MAX_PATHS] {};
        uint64_t firstReady[CCU_PROFILE_MAX_PATHS] {};
        if (windowActive_ && trackedPathCount_ < pathCount) {
            trackedPathCount_ = pathCount;
        }
        bool matched = false;
        for (;;) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if ((pendingMask & (1U << p)) == 0U) {
                    continue;
                }
                const uint64_t r0 = detailedPollStats_ ? Detail::ReadCycleCounter() : 0U;
                const uint64_t val = Detail::ReadRegSyncWithBackoff(ackAddrs[p], effBackoff);
                const uint64_t r1 = Detail::ReadCycleCounter();
                if (windowActive_) {
                    if (detailedPollStats_) {
                        RecordPollReadSample(r0, r1, prevReadEnd);
                    } else {
                        ++pollReadCount_;
                    }
                }
                prevReadEnd = r1;
                if ((val & pathMasks[p]) == pathMasks[p]) {
                    seen[p] = true;
                    firstReady[p] = r1;
                    pendingMask &= ~(1U << p);
                    if (pendingMask == 0U) {
                        matched = true;
                        break;
                    }
                }
            }
            if (matched) {
                break;
            }
            if (prevReadEnd - waitStart >= timeoutCycles) {
                break;
            }
        }
        if (windowActive_) {
            residualCreditWaitCycles_ += (prevReadEnd - waitStart);
            ++creditWaitCount_;
            if (matched) {
                for (uint32_t p = 0U; p < pathCount; ++p) {
                    if (seen[p] && prevReadEnd > firstReady[p]) {
                        pathCreditSkewCycles_[p] += (prevReadEnd - firstReady[p]);
                    }
                }
            }
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t waitStart = Detail::ReadCycleCounter();
        for (;;) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if ((pendingMask & (1U << p)) == 0U) {
                    continue;
                }
                if ((Detail::ReadRegSyncWithBackoff(ackAddrs[p], effBackoff) & pathMasks[p]) == pathMasks[p]) {
                    pendingMask &= ~(1U << p);
                    if (pendingMask == 0U) {
                        return true;
                    }
                }
            }
            if (Detail::ReadCycleCounter() - waitStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    TILEXR_PROFILE_DEVICE void MarkTailDrainBegin()
    {
#if TILEXR_PROFILE_ACTIVE
        if (windowActive_) {
            const uint64_t now = Detail::ReadCycleCounter();
            tailDrainPendingStart_ = (now >= latestSectionEnd_) ? now : latestSectionEnd_;
            tailDrainPending_ = true;
            if (!hasTailDrainAnchor_) {
                tailDrainBegin_ = tailDrainPendingStart_;
                hasTailDrainAnchor_ = true;
            }
        }
#endif
    }

    // 执行末尾完成等待并记录 [lastNegativeBegin, doneObservedEnd] 三明治可见性上下界。
    TILEXR_PROFILE_DEVICE bool WaitDoneCke(
        RegAddress doneAddr,
        uint64_t mask,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
#if TILEXR_PROFILE_ACTIVE
        const uint64_t pollStart = Detail::ReadCycleCounter();
        uint64_t segStart = tailDrainPending_ ? tailDrainPendingStart_ : pollStart;
        if (segStart < latestSectionEnd_) {
            segStart = latestSectionEnd_;
        }
        if (windowActive_ && !hasTailDrainAnchor_) {
            tailDrainBegin_ = segStart;
            hasTailDrainAnchor_ = true;
        }
        uint64_t lastNegBegin = hasFirstCommit_ ? firstCommitBegin_ : segStart;
        if (segStart > lastNegBegin) {
            lastNegBegin = segStart;
        }
        uint64_t prevReadEnd = pollStart;
        bool matched = false;
        for (;;) {
            const uint64_t r0 = detailedPollStats_ ? Detail::ReadCycleCounter() : prevReadEnd;
            const uint64_t val = Detail::ReadRegSyncWithBackoff(doneAddr, effBackoff);
            const uint64_t r1 = Detail::ReadCycleCounter();
            if (windowActive_) {
                if (detailedPollStats_) {
                    RecordPollReadSample(r0, r1, prevReadEnd);
                } else {
                    ++pollReadCount_;
                }
            }
            prevReadEnd = r1;
            if ((val & mask) == mask) {
                matched = true;
                if (windowActive_) {
                    doneLastNegBegin_ = lastNegBegin;
                    doneObservedEnd_ = r1;
                    hasDoneObserved_ = true;
                    tailDrainCycles_ += (r1 >= segStart) ? (r1 - segStart) : 0U;
                    tailDrainPending_ = false;
                    AdvanceSectionEnd(r1);
                }
                break;
            }
            lastNegBegin = r0;
            if (r1 - pollStart >= timeoutCycles) {
                break;
            }
        }
        if (!matched && windowActive_) {
            tailDrainCycles_ += (prevReadEnd >= segStart) ? (prevReadEnd - segStart) : 0U;
            tailDrainPending_ = false;
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t pollStart = Detail::ReadCycleCounter();
        for (;;) {
            if ((Detail::ReadRegSyncWithBackoff(doneAddr, effBackoff) & mask) == mask) {
                return true;
            }
            if (Detail::ReadCycleCounter() - pollStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    // 单次轮询同一 16-bit CKE 寄存器，零额外 MMIO 读取独立捕获最多 CCU_PROFILE_MAX_PATHS (8) 个物理方向各自首次完成的时间戳。
    TILEXR_PROFILE_DEVICE bool WaitMultiPathDoneCke(
        RegAddress doneAddr,
        const uint64_t* pathMasks,
        uint32_t pathCount,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        if (pathMasks == nullptr || pathCount == 0U || pathCount > CCU_PROFILE_MAX_PATHS) {
            return false;
        }
        uint64_t combinedMask = 0U;
        for (uint32_t p = 0U; p < pathCount; ++p) {
            if (pathMasks[p] == 0U) {
                return false;
            }
            combinedMask |= pathMasks[p];
        }
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
#if TILEXR_PROFILE_ACTIVE
        const uint64_t pollStart = Detail::ReadCycleCounter();
        uint64_t segStart = tailDrainPending_ ? tailDrainPendingStart_ : pollStart;
        if (segStart < latestSectionEnd_) {
            segStart = latestSectionEnd_;
        }
        if (windowActive_ && !hasTailDrainAnchor_) {
            tailDrainBegin_ = segStart;
            hasTailDrainAnchor_ = true;
        }
        uint64_t lastNegBegin = hasFirstCommit_ ? firstCommitBegin_ : segStart;
        if (segStart > lastNegBegin) {
            lastNegBegin = segStart;
        }
        if (windowActive_) {
            if (trackedPathCount_ < pathCount) {
                trackedPathCount_ = pathCount;
            }
            for (uint32_t p = 0U; p < pathCount; ++p) {
                pathObserved_[p] = false;
                pathDoneEnd_[p] = 0U;
            }
        }
        uint64_t prevReadEnd = pollStart;
        bool matched = false;
        for (;;) {
            const uint64_t r0 = detailedPollStats_ ? Detail::ReadCycleCounter() : prevReadEnd;
            const uint64_t val = Detail::ReadRegSyncWithBackoff(doneAddr, effBackoff);
            const uint64_t r1 = Detail::ReadCycleCounter();
            if (windowActive_) {
                if (detailedPollStats_) {
                    RecordPollReadSample(r0, r1, prevReadEnd);
                } else {
                    ++pollReadCount_;
                }
                for (uint32_t p = 0U; p < pathCount; ++p) {
                    if (!pathObserved_[p] && (val & pathMasks[p]) == pathMasks[p]) {
                        pathObserved_[p] = true;
                        pathDoneEnd_[p] = r1;
                    }
                }
            }
            prevReadEnd = r1;
            if ((val & combinedMask) == combinedMask) {
                matched = true;
                if (windowActive_) {
                    doneLastNegBegin_ = lastNegBegin;
                    doneObservedEnd_ = r1;
                    hasDoneObserved_ = true;
                    tailDrainCycles_ += (r1 >= segStart) ? (r1 - segStart) : 0U;
                    tailDrainPending_ = false;
                    AdvanceSectionEnd(r1);
                }
                break;
            }
            lastNegBegin = r0;
            if (r1 - pollStart >= timeoutCycles) {
                break;
            }
        }
        if (!matched && windowActive_) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if (!pathObserved_[p]) {
                    pathDoneEnd_[p] = prevReadEnd;
                    pathObserved_[p] = true;
                }
            }
            tailDrainCycles_ += (prevReadEnd >= segStart) ? (prevReadEnd - segStart) : 0U;
            tailDrainPending_ = false;
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t pollStart = Detail::ReadCycleCounter();
        for (;;) {
            if ((Detail::ReadRegSyncWithBackoff(doneAddr, effBackoff) & combinedMask) == combinedMask) {
                return true;
            }
            if (Detail::ReadCycleCounter() - pollStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    // 轮询多个独立 CKE 寄存器地址（如跨双 Die / 每 Mission 独立完成位），对已完工地址不再重复读取，
    // 独立捕获最多 CCU_PROFILE_MAX_PATHS (8) 路首次完成时刻。
    TILEXR_PROFILE_DEVICE bool WaitMultiAddressDoneCke(
        const RegAddress* doneAddrs,
        const uint64_t* pathMasks,
        uint32_t pathCount,
        uint64_t timeoutCycles,
        bool fastPoll = true,
        uint32_t backoffNops = 0xFFFFFFFFU)
    {
        if (doneAddrs == nullptr || pathMasks == nullptr ||
            pathCount == 0U || pathCount > CCU_PROFILE_MAX_PATHS) {
            return false;
        }
        for (uint32_t p = 0U; p < pathCount; ++p) {
            if (doneAddrs[p] == 0U || pathMasks[p] == 0U) {
                return false;
            }
        }
        const uint32_t effBackoff = ResolveBackoffNops(fastPoll, backoffNops);
        uint32_t pendingMask = (1U << pathCount) - 1U;
#if TILEXR_PROFILE_ACTIVE
        const uint64_t pollStart = Detail::ReadCycleCounter();
        uint64_t segStart = tailDrainPending_ ? tailDrainPendingStart_ : pollStart;
        if (segStart < latestSectionEnd_) {
            segStart = latestSectionEnd_;
        }
        if (windowActive_ && !hasTailDrainAnchor_) {
            tailDrainBegin_ = segStart;
            hasTailDrainAnchor_ = true;
        }
        uint64_t lastNegBegin = hasFirstCommit_ ? firstCommitBegin_ : segStart;
        if (segStart > lastNegBegin) {
            lastNegBegin = segStart;
        }
        if (windowActive_) {
            if (trackedPathCount_ < pathCount) {
                trackedPathCount_ = pathCount;
            }
            for (uint32_t p = 0U; p < pathCount; ++p) {
                pathObserved_[p] = false;
                pathDoneEnd_[p] = 0U;
            }
        }
        uint64_t prevReadEnd = pollStart;
        bool matched = false;
        for (;;) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if ((pendingMask & (1U << p)) == 0U) {
                    continue;
                }
                const uint64_t r0 = detailedPollStats_ ? Detail::ReadCycleCounter() : prevReadEnd;
                const uint64_t val = Detail::ReadRegSyncWithBackoff(doneAddrs[p], effBackoff);
                const uint64_t r1 = Detail::ReadCycleCounter();
                if (windowActive_) {
                    if (detailedPollStats_) {
                        RecordPollReadSample(r0, r1, prevReadEnd);
                    } else {
                        ++pollReadCount_;
                    }
                }
                prevReadEnd = r1;
                if ((val & pathMasks[p]) == pathMasks[p]) {
                    if (windowActive_) {
                        pathObserved_[p] = true;
                        pathDoneEnd_[p] = r1;
                    }
                    pendingMask &= ~(1U << p);
                    if (pendingMask == 0U) {
                        matched = true;
                        if (windowActive_) {
                            doneLastNegBegin_ = lastNegBegin;
                            doneObservedEnd_ = r1;
                            hasDoneObserved_ = true;
                            tailDrainCycles_ += (r1 >= segStart) ? (r1 - segStart) : 0U;
                            tailDrainPending_ = false;
                            AdvanceSectionEnd(r1);
                        }
                        break;
                    }
                } else {
                    lastNegBegin = r0;
                }
            }
            if (matched) {
                break;
            }
            if (prevReadEnd - pollStart >= timeoutCycles) {
                break;
            }
        }
        if (!matched && windowActive_) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if (!pathObserved_[p]) {
                    pathDoneEnd_[p] = prevReadEnd;
                    pathObserved_[p] = true;
                }
            }
            tailDrainCycles_ += (prevReadEnd >= segStart) ? (prevReadEnd - segStart) : 0U;
            tailDrainPending_ = false;
            AdvanceSectionEnd(prevReadEnd);
        }
        return matched;
#else
        const uint64_t pollStart = Detail::ReadCycleCounter();
        for (;;) {
            for (uint32_t p = 0U; p < pathCount; ++p) {
                if ((pendingMask & (1U << p)) == 0U) {
                    continue;
                }
                if ((Detail::ReadRegSyncWithBackoff(doneAddrs[p], effBackoff) & pathMasks[p]) == pathMasks[p]) {
                    pendingMask &= ~(1U << p);
                    if (pendingMask == 0U) {
                        return true;
                    }
                }
            }
            if (Detail::ReadCycleCounter() - pollStart >= timeoutCycles) {
                return false;
            }
        }
#endif
    }

    // 多独立 CKE 地址（例如双 Die 每 Mission / Worker 独立 MissionDoneCke，或算子边算边探 hook）收口完成后，
    // 将实测捕获的各物理方向完成时刻与轮询开销无损汇入影子探针，直接复用官方解码与 Perfetto 导出。
    TILEXR_PROFILE_DEVICE void RecordMultiAddressDrain(
        uint64_t lastNegBegin,
        uint64_t doneObservedEnd,
        uint64_t drainWaitCycles,
        uint64_t pollReadCycles,
        uint64_t maxSinglePollCycles,
        uint64_t maxGapCycles,
        uint64_t pollCount,
        const uint64_t* pathDoneCycles,
        uint32_t pathCount)
    {
#if TILEXR_PROFILE_ACTIVE
        if (!windowActive_) {
            return;
        }
        const uint64_t minAnchor = hasFirstCommit_ ? firstCommitEnd_ : windowBegin_;
        const uint64_t obsEnd = (doneObservedEnd >= minAnchor) ? doneObservedEnd : minAnchor;
        if (!hasTailDrainAnchor_ || tailDrainBegin_ < minAnchor || tailDrainBegin_ > obsEnd) {
            tailDrainBegin_ = (!hasTailDrainAnchor_ || tailDrainBegin_ < minAnchor) ? minAnchor : obsEnd;
            hasTailDrainAnchor_ = true;
        }
        uint64_t negBegin = lastNegBegin;
        const uint64_t minNeg = hasFirstCommit_ ? firstCommitBegin_ : windowBegin_;
        if (negBegin < minNeg) {
            negBegin = minNeg;
        }
        if (negBegin > obsEnd) {
            negBegin = obsEnd;
        }
        doneLastNegBegin_ = negBegin;
        doneObservedEnd_ = obsEnd;
        hasDoneObserved_ = true;
        tailDrainCycles_ += drainWaitCycles;
        tailDrainPending_ = false;
        pollReadTotalCycles_ += pollReadCycles;
        const uint64_t cappedMaxSingle =
            (maxSinglePollCycles <= pollReadCycles) ? maxSinglePollCycles : pollReadCycles;
        if (cappedMaxSingle > maxPollReadCycles_) {
            maxPollReadCycles_ = cappedMaxSingle;
        }
        if (maxGapCycles > maxPollGapCycles_) {
            maxPollGapCycles_ = maxGapCycles;
        }
        pollReadCount_ += pollCount;
        const uint32_t cappedPaths = (pathDoneCycles != nullptr && pathCount <= CCU_PROFILE_MAX_PATHS)
            ? pathCount
            : ((pathDoneCycles != nullptr) ? CCU_PROFILE_MAX_PATHS : 0U);
        if (cappedPaths > trackedPathCount_) {
            trackedPathCount_ = cappedPaths;
        }
        for (uint32_t p = 0U; p < cappedPaths; ++p) {
            uint64_t pTs = pathDoneCycles[p];
            if (pTs < minNeg) {
                pTs = minNeg;
            }
            if (pTs > obsEnd) {
                pTs = obsEnd;
            }
            pathDoneEnd_[p] = pTs;
            pathObserved_[p] = true;
        }
        AdvanceSectionEnd(obsEnd);
#else
        (void)lastNegBegin;
        (void)doneObservedEnd;
        (void)drainWaitCycles;
        (void)pollReadCycles;
        (void)maxSinglePollCycles;
        (void)maxGapCycles;
        (void)pollCount;
        (void)pathDoneCycles;
        (void)pathCount;
#endif
    }

    TILEXR_PROFILE_DEVICE uint64_t EndWindow()
    {
#if TILEXR_PROFILE_ACTIVE
        const uint64_t now = Detail::ReadCycleCounter();
        if (!hasTailDrainAnchor_) {
            tailDrainBegin_ = latestSectionEnd_;
            hasTailDrainAnchor_ = true;
        }
        if (!hasDoneObserved_) {
            const uint64_t anchor =
                (tailDrainBegin_ >= latestSectionEnd_) ? tailDrainBegin_ : latestSectionEnd_;
            doneLastNegBegin_ = anchor;
            doneObservedEnd_ = anchor;
        }
        uint64_t minEnd = doneObservedEnd_;
        if (latestSectionEnd_ > minEnd) {
            minEnd = latestSectionEnd_;
        }
        windowEnd_ = (now >= minEnd) ? now : minEnd;
        windowActive_ = false;
        return windowEnd_;
#else
        return 0U;
#endif
    }

    // 仅在窗口结束后调用，将片上累加结果经 TileXR::Profiling::DirectWriter 一次性写入独占 GM lane。
    TILEXR_PROFILE_DEVICE void Publish(
        TileXR::Profiling::Detail::DeviceArgsAddress descriptor,
        uint32_t logicalLane,
        uint64_t expectedGeneration = 0U)
    {
#if TILEXR_PROFILE_ACTIVE
        if (descriptor == nullptr) {
            return;
        }
        if (windowActive_) {
            EndWindow();
        }
        TileXR::Profiling::DirectWriter writer;
        writer.Initialize(descriptor, logicalLane, expectedGeneration);
        writer.RecordAt(WindowBegin, windowBegin_);
        writer.RecordAt(FirstCommitBegin, firstCommitBegin_);

        struct OrderedEvent {
            uint64_t ts;
            uint32_t id;
        };
        OrderedEvent mid[4U + CCU_PROFILE_MAX_PATHS];
        uint32_t midCnt = 0U;
        mid[midCnt++] = {firstCommitEnd_, FirstCommitEnd};
        mid[midCnt++] = {tailDrainBegin_, TailDrainBegin};
        mid[midCnt++] = {doneLastNegBegin_, DoneLastNegativeBegin};
        mid[midCnt++] = {doneObservedEnd_, DoneObservedEnd};
        const uint64_t pathUpperBound = hasDoneObserved_ ? doneObservedEnd_ : windowEnd_;
        for (uint32_t p = 0U; p < trackedPathCount_; ++p) {
            if (!pathObserved_[p]) {
                continue;
            }
            uint64_t pTs = pathDoneEnd_[p];
            if (pTs < firstCommitBegin_) {
                pTs = firstCommitBegin_;
            }
            if (pTs > pathUpperBound) {
                pTs = pathUpperBound;
            }
            mid[midCnt++] = {pTs, Path0DoneObserved + p};
        }
        for (uint32_t i = 1U; i < midCnt; ++i) {
            const OrderedEvent cur = mid[i];
            uint32_t j = i;
            while (j > 0U && mid[j - 1U].ts > cur.ts) {
                mid[j] = mid[j - 1U];
                --j;
            }
            mid[j] = cur;
        }
        for (uint32_t i = 0U; i < midCnt; ++i) {
            writer.RecordAt(mid[i].id, mid[i].ts);
        }
        writer.RecordAt(WindowEnd, windowEnd_);

        uint64_t cursor = windowEnd_;
        writer.RecordAt(PartitionAnchor, cursor);
        cursor += xnPublishCycles_;
        writer.RecordAt(PartitionAfterXnPublish, cursor);
        cursor += commitCycles_;
        writer.RecordAt(PartitionAfterCommit, cursor);
        cursor += residualCreditWaitCycles_;
        writer.RecordAt(PartitionAfterResidualCreditWait, cursor);
        cursor += tailDrainCycles_;
        writer.RecordAt(PartitionAfterTailDrain, cursor);

        cursor += pollReadTotalCycles_;
        writer.RecordAt(PollAfterReadTotal, cursor);
        cursor += maxPollReadCycles_;
        writer.RecordAt(PollAfterMaxSingleRead, cursor);
        cursor += maxPollGapCycles_;
        writer.RecordAt(PollAfterMaxGap, cursor);

        cursor += xnWriteCount_;
        writer.RecordAt(CounterAfterXnWrites, cursor);
        cursor += commitCount_;
        writer.RecordAt(CounterAfterCommits, cursor);
        cursor += creditWaitCount_;
        writer.RecordAt(CounterAfterCreditWaits, cursor);
        cursor += pollReadCount_;
        writer.RecordAt(CounterAfterPollReads, cursor);
        for (uint32_t p = 0U; p < trackedPathCount_; ++p) {
            cursor += pathCreditSkewCycles_[p];
            writer.RecordAt(Path0CreditSkewAfter + p, cursor);
        }
        writer.Publish();
#else
        (void)descriptor;
        (void)logicalLane;
        (void)expectedGeneration;
#endif
    }

private:
    static TILEXR_PROFILE_DEVICE uint32_t ResolveBackoffNops(bool fastPoll, uint32_t backoffNops)
    {
        return (backoffNops == 0xFFFFFFFFU) ? (fastPoll ? 0U : 800U) : backoffNops;
    }

#if TILEXR_PROFILE_ACTIVE
    TILEXR_PROFILE_DEVICE void RecordPollReadSample(uint64_t r0, uint64_t r1, uint64_t prevReadEnd)
    {
        if (!windowActive_) {
            return;
        }
        const uint64_t rCycles = r1 - r0;
        const uint64_t gap = r0 - prevReadEnd;
        pollReadTotalCycles_ += rCycles;
        if (rCycles > maxPollReadCycles_) {
            maxPollReadCycles_ = rCycles;
        }
        if (gap > maxPollGapCycles_) {
            maxPollGapCycles_ = gap;
        }
        ++pollReadCount_;
    }

    TILEXR_PROFILE_DEVICE void AdvanceSectionEnd(uint64_t endTick)
    {
        if (endTick > latestSectionEnd_) {
            latestSectionEnd_ = endTick;
        }
        if (tailDrainPending_ && tailDrainPendingStart_ < endTick) {
            tailDrainPendingStart_ = endTick;
            tailDrainBegin_ = endTick;
        }
    }

    uint64_t windowBegin_ = 0U;
    uint64_t windowEnd_ = 0U;
    uint64_t firstCommitBegin_ = 0U;
    uint64_t firstCommitEnd_ = 0U;
    uint64_t tailDrainBegin_ = 0U;
    uint64_t tailDrainPendingStart_ = 0U;
    uint64_t doneLastNegBegin_ = 0U;
    uint64_t doneObservedEnd_ = 0U;
    uint64_t latestSectionEnd_ = 0U;
    uint64_t batchBegin_ = 0U;

    uint64_t xnPublishCycles_ = 0U;
    uint64_t commitCycles_ = 0U;
    uint64_t residualCreditWaitCycles_ = 0U;
    uint64_t tailDrainCycles_ = 0U;
    uint64_t pollReadTotalCycles_ = 0U;
    uint64_t maxPollReadCycles_ = 0U;
    uint64_t maxPollGapCycles_ = 0U;

    uint64_t xnWriteCount_ = 0U;
    uint64_t commitCount_ = 0U;
    uint64_t creditWaitCount_ = 0U;
    uint64_t pollReadCount_ = 0U;

    bool hasFirstCommit_ = false;
    bool hasTailDrainAnchor_ = false;
    bool tailDrainPending_ = false;
    bool hasDoneObserved_ = false;
    uint32_t trackedPathCount_ = 0U;
    uint64_t pathDoneEnd_[CCU_PROFILE_MAX_PATHS] {};
    uint64_t pathCreditSkewCycles_[CCU_PROFILE_MAX_PATHS] {};
    bool pathObserved_[CCU_PROFILE_MAX_PATHS] {};
    bool detailedPollStats_ = true;
    bool windowActive_ = false;
#endif
};

} } // namespace TileXR::CcuProfiling

#endif // TILEXR_COMM_CCU_DEVICE_PROFILING_H
