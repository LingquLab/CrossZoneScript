/* Copyright (c) 2026 TileXR Project.
 * Maxed-out multi-peer split-core AIV kernel for 8-node 64-rank CLOS-only URMA + MEM benchmark.
 */
#include "abi.h"
#include "kernel_operator.h"
#include "simt_api/device_functions.h"
#include <tilexr/comm/udma/device/api.h>

using namespace AscendC;

namespace ClosScaleBench {

__simt_vf__ __aicore__ LAUNCH_BOUND(kFanoutThreads) inline void BuildMultiPeerSimt(
    __ubuf__ uint64_t *out,
    __ubuf__ const uint64_t *tplTable,
    __ubuf__ const uint32_t *packedTasks,
    uint32_t count,
    uint32_t batchHead,
    uint32_t sqDepth,
    uint32_t isLastBatch,
    uint64_t slotByteOffset,
    uint32_t chunkBytes)
{
    const uint32_t mask = sqDepth - 1U;
    for (uint32_t i = threadIdx.x; i < count; i += kFanoutThreads) {
        const uint32_t packed = packedTasks[i];
        const uint32_t peer = packed >> 24;
        const uint32_t chunk = packed & 0x00FFFFFFU;
        const uint32_t h = batchHead + i;
        const uint32_t flag = (isLastBatch != 0U && i + 1U == count) ? kSqeFlagFencedCompletion : 0U;
        const uint32_t headWord = (h & mask) | (flag << 16) | ((h & sqDepth) ? 0U : (1U << 31));
        const uint64_t byteOff = slotByteOffset + uint64_t(chunk) * uint64_t(chunkBytes);
        auto *tpl = tplTable + uint64_t(peer) * 8ULL;
        auto *wqe = out + uint64_t(i) * 8ULL;
        wqe[0] = tpl[0] | uint64_t(headWord);
        wqe[1] = tpl[1];
        wqe[2] = tpl[2];
        wqe[3] = tpl[3];
        wqe[4] = tpl[4];
        wqe[5] = tpl[5] + byteOff;
        wqe[6] = tpl[6];
        wqe[7] = tpl[7] + byteOff;
    }
}

template <HardEvent Event>
__aicore__ inline void Sync()
{
    SetFlag<Event>(EVENT_ID0);
    WaitFlag<Event>(EVENT_ID0);
}

__aicore__ inline void WriteU64Dev(uint64_t value, __gm__ uint32_t *dst)
{
    st_dev(uint32_t(value), dst, 0);
    st_dev(uint32_t(value >> 32), dst + 1, 0);
}

__aicore__ inline void WriteTiming(GM_ADDR timings, uint32_t blockIdx,
    uint64_t startCycle, uint64_t submitDoneCycle, uint64_t endCycle,
    uint32_t role, uint32_t taskCount)
{
    if (timings == nullptr) {
        return;
    }
    auto *dst = reinterpret_cast<__gm__ uint32_t *>(timings) +
        uint64_t(blockIdx) * (sizeof(CoreTiming) / sizeof(uint32_t));
    WriteU64Dev(startCycle, dst + 0);
    WriteU64Dev(submitDoneCycle, dst + 2);
    WriteU64Dev(endCycle, dst + 4);
    st_dev(role, dst + 6, 0);
    st_dev(taskCount, dst + 7, 0);
}

__aicore__ inline void DrainCq(const __gm__ CoreDesc &q)
{
    if (q.cqeCount == 0U) {
        return;
    }
    auto *cqWords = reinterpret_cast<__gm__ uint32_t *>(q.cqBase);
    GlobalTensor<uint32_t> entries;
    entries.SetGlobalBuffer(cqWords);
    const uint32_t mask = q.cqMask;
    const uint32_t shift = q.cqShift - 2;
    uint32_t tail = q.cqBegin;
    const uint32_t end = q.cqBegin + q.cqeCount;
    for (; tail != end; ++tail) {
        const uint32_t index = (tail & mask) << shift;
        const uint32_t previous = (tail & (mask + 1U)) ? 4U : 0U;
        uint32_t header;
        do {
            DataCacheCleanAndInvalid<uint32_t, CacheLine::SINGLE_CACHE_LINE, DcciDst::CACHELINE_OUT>(
                entries[index]);
            header = ld_dev(cqWords + index, 0);
        } while ((header & 4U) == previous);
    }
    st_dev(q.finalHead, reinterpret_cast<__gm__ uint32_t *>(q.sqHead), 0);
    st_dev(q.finalHead, reinterpret_cast<__gm__ uint32_t *>(q.sqTail), 0);
    st_dev(end, reinterpret_cast<__gm__ uint32_t *>(q.cqTail), 0);
    st_dev(end & 0xFFFFFFU, reinterpret_cast<__gm__ uint32_t *>(q.cqDoorbell), 0);
}

__aicore__ inline void IssueBatchMte3(
    LocalTensor<uint8_t> &output, uint64_t sqBase,
    const __gm__ Batch &b, uint32_t stage, uint32_t stageWqeBytes)
{
    const uint32_t first = b.firstBytes;
    const uint32_t second = b.secondBytes;
    const uint32_t wqeOff = stage * stageWqeBytes;
    TileXR::UDMAMte3CopyToSq(output, wqeOff, reinterpret_cast<GM_ADDR>(sqBase + b.sqOffset), first);
    if (second != 0U) {
        TileXR::UDMAMte3CopyToSq(output, wqeOff + first, reinterpret_cast<GM_ADDR>(sqBase), second);
    }
}

__aicore__ inline void RunUrmaCore(const __gm__ CoreDesc &q, const __gm__ Batch *bt,
    GM_ADDR indices, GM_ADDR peerTables, GM_ADDR timings, uint32_t blockIdx)
{
    constexpr uint32_t kStageIdxWords = kMaxBatch + 8U; // 72 u32 = 288 B (32B aligned)
    constexpr uint32_t kStageWqeBytes = kMaxBatch * kBbBytes; // 4096 B
    constexpr uint32_t kTplTableBytes = kMaxPeers * kBbBytes; // 4096 B

    TPipe pipe;
    TBuf<TPosition::VECCALC> tplBuf, idxBuf, wqeBuf;
    pipe.InitBuffer(tplBuf, kTplTableBytes);
    pipe.InitBuffer(idxBuf, 2U * kStageIdxWords * sizeof(uint32_t));
    pipe.InitBuffer(wqeBuf, 2U * kStageWqeBytes);
    auto tplTensor = tplBuf.Get<uint64_t>();
    auto idxTensor = idxBuf.Get<uint32_t>();
    auto wqeTensor = wqeBuf.Get<uint8_t>();

    const uint32_t totalBatches = q.batches;
    if (totalBatches == 0U) {
        WriteTiming(timings, blockIdx, 0, 0, 0, q.role, 0);
        return;
    }

    const uint64_t startCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());

    // Cache all peer WQE templates (numPeers * 64B <= 4 KiB) once in UB
    {
        auto tplU32 = tplBuf.Get<uint32_t>();
        GlobalTensor<uint32_t> gmTpl;
        gmTpl.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(peerTables + q.peerTableByteOffset));
        const uint32_t copyWords = q.numPeers * (kBbBytes / sizeof(uint32_t));
        DataCopy(tplU32, gmTpl, copyWords);
        SetFlag<HardEvent::MTE2_V>(EVENT_ID2);
        WaitFlag<HardEvent::MTE2_V>(EVENT_ID2);
    }
    auto *tplPtr = reinterpret_cast<__ubuf__ const uint64_t *>(tplTensor.GetPhyAddr());

    const uint64_t sqBase = q.sqBase;
    const uint64_t slotByteOffset = q.slotByteOffset;
    const uint32_t sqDepth = q.sqDepth;
    const uint32_t chunkBytes = q.chunkBytes;
    auto *doorbell = reinterpret_cast<__gm__ uint32_t *>(q.sqDoorbell);
    auto *idxBase = reinterpret_cast<__ubuf__ uint32_t *>(idxTensor.GetPhyAddr());
    auto *wqeBase = reinterpret_cast<__ubuf__ uint8_t *>(wqeTensor.GetPhyAddr());

    // Batch 0
    {
        const auto &b0 = bt[0];
        const uint32_t copyWords = (b0.count + 7U) & ~7U;
        GlobalTensor<uint32_t> srcIdx;
        srcIdx.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(indices + b0.idxByteOffset));
        DataCopy(idxTensor[0], srcIdx, copyWords);
        SetFlag<HardEvent::MTE2_V>(EVENT_ID0);
        WaitFlag<HardEvent::MTE2_V>(EVENT_ID0);
        AscendC::Simt::VF_CALL<BuildMultiPeerSimt>(AscendC::Simt::Dim3{kFanoutThreads, 1, 1},
            reinterpret_cast<__ubuf__ uint64_t *>(wqeBase), tplPtr, idxBase,
            b0.count, b0.headStart, sqDepth, b0.isLastBatch, slotByteOffset, chunkBytes);
        SetFlag<HardEvent::V_MTE3>(EVENT_ID0);
        WaitFlag<HardEvent::V_MTE3>(EVENT_ID0);
        IssueBatchMte3(wqeTensor, sqBase, b0, 0U, kStageWqeBytes);
        SetFlag<HardEvent::MTE3_S>(EVENT_ID0);
    }

    // 2-stage double-buffered pipeline for batches 1 .. totalBatches - 1
    for (uint32_t batch = 1U; batch < totalBatches; ++batch) {
        const uint32_t cur = batch & 1U;
        const uint32_t prev = cur ^ 1U;
        const event_t curEvt = cur ? EVENT_ID1 : EVENT_ID0;
        const event_t prevEvt = prev ? EVENT_ID1 : EVENT_ID0;
        const auto &b = bt[batch];
        const uint32_t copyWords = (b.count + 7U) & ~7U;

        GlobalTensor<uint32_t> srcIdx;
        srcIdx.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(indices + b.idxByteOffset));
        DataCopy(idxTensor[cur * kStageIdxWords], srcIdx, copyWords);
        SetFlag<HardEvent::MTE2_V>(curEvt);
        WaitFlag<HardEvent::MTE2_V>(curEvt);
        AscendC::Simt::VF_CALL<BuildMultiPeerSimt>(AscendC::Simt::Dim3{kFanoutThreads, 1, 1},
            reinterpret_cast<__ubuf__ uint64_t *>(wqeBase + cur * kStageWqeBytes), tplPtr,
            idxBase + cur * kStageIdxWords,
            b.count, b.headStart, sqDepth, b.isLastBatch, slotByteOffset, chunkBytes);
        SetFlag<HardEvent::V_MTE3>(curEvt);

        WaitFlag<HardEvent::MTE3_S>(prevEvt);
        st_dev(bt[batch - 1U].finalHead, doorbell, 0);

        WaitFlag<HardEvent::V_MTE3>(curEvt);
        IssueBatchMte3(wqeTensor, sqBase, b, cur, kStageWqeBytes);
        SetFlag<HardEvent::MTE3_S>(curEvt);
    }

    const event_t lastEvt = ((totalBatches - 1U) & 1U) ? EVENT_ID1 : EVENT_ID0;
    WaitFlag<HardEvent::MTE3_S>(lastEvt);
    st_dev(bt[totalBatches - 1U].finalHead, doorbell, 0);
    const uint64_t submitDoneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());

    DrainCq(q);
    const uint64_t endCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
    WriteTiming(timings, blockIdx, startCycle, submitDoneCycle, endCycle, q.role, q.totalTasks);
}

__aicore__ inline void RunMemCore(const __gm__ CoreDesc &q, GM_ADDR indices,
    GM_ADDR peerTables, GM_ADDR timings, uint32_t blockIdx)
{
    constexpr uint32_t kScratchBytes = 128U * 1024U; // 128 KiB UB data scratch
    constexpr uint32_t kMaxTileBytes = 64U * 1024U;
    constexpr uint32_t kIdxWinWords = 4096U;         // 16 KiB UB task window
    constexpr uint32_t kPeerBaseBytes = 2U * kMaxPeers * sizeof(uint64_t); // 1 KiB

    TPipe pipe;
    TBuf<TPosition::VECCALC> scratch, idxBuf, peerBaseBuf;
    pipe.InitBuffer(scratch, kScratchBytes);
    pipe.InitBuffer(idxBuf, kIdxWinWords * sizeof(uint32_t));
    pipe.InitBuffer(peerBaseBuf, kPeerBaseBytes);
    auto temp = scratch.Get<uint32_t>();
    auto idxLocal = idxBuf.Get<uint32_t>();
    auto peerBasesU32 = peerBaseBuf.Get<uint32_t>();

    const uint32_t totalTasks = q.totalTasks;
    if (totalTasks == 0U) {
        WriteTiming(timings, blockIdx, 0, 0, 0, q.role, 0);
        return;
    }

    const uint64_t startCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());

    // Cache peer local/remote base addresses (1 KiB) once in UB
    {
        GlobalTensor<uint32_t> gmBase;
        gmBase.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(peerTables + q.peerTableByteOffset));
        DataCopy(peerBasesU32, gmBase, kPeerBaseBytes / sizeof(uint32_t));
        Sync<HardEvent::MTE2_S>();
    }
    auto *localBases = reinterpret_cast<__ubuf__ const uint64_t *>(peerBasesU32.GetPhyAddr());
    auto *remoteBases = localBases + kMaxPeers;

    const uint64_t slotByteOffset = q.slotByteOffset;
    const uint32_t chunkBytes = q.chunkBytes;
    const uint32_t chunkWords = chunkBytes / sizeof(uint32_t);
    auto *idxPtr = reinterpret_cast<__ubuf__ const uint32_t *>(idxLocal.GetPhyAddr());

    if (chunkBytes <= kMaxTileBytes) {
        uint32_t numEvents = 8U;
        uint32_t groupChunks = 1U;
        if (chunkBytes <= 16U * 1024U) {
            numEvents = 8U;
            const uint32_t maxByUb = (16U * 1024U) / chunkBytes;
            const uint32_t maxByTasks = (totalTasks >= numEvents) ? (totalTasks / numEvents) : 1U;
            groupChunks = (maxByUb < maxByTasks) ? maxByUb : maxByTasks;
            if (groupChunks == 0U) {
                groupChunks = 1U;
            }
        } else if (chunkBytes <= 32U * 1024U) {
            numEvents = 4U;
            groupChunks = 1U;
        } else {
            numEvents = 2U;
            groupChunks = 1U;
        }
        const uint32_t groupWords = groupChunks * chunkWords;

        for (uint32_t s = 0U; s < numEvents; ++s) {
            SetFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
        }

        uint32_t groupStep = 0U;
        for (uint32_t winStart = 0U; winStart < totalTasks; winStart += kIdxWinWords) {
            const uint32_t winCount = (totalTasks - winStart < kIdxWinWords) ? (totalTasks - winStart) : kIdxWinWords;
            const uint32_t copyIdxWords = (winCount + 7U) & ~7U;
            GlobalTensor<uint32_t> gmIdx;
            gmIdx.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(
                indices + q.idxByteOffset + winStart * sizeof(uint32_t)));
            DataCopy(idxLocal, gmIdx, copyIdxWords);
            Sync<HardEvent::MTE2_S>();

            for (uint32_t pos = 0U; pos < winCount; pos += groupChunks) {
                const uint32_t cnt = (winCount - pos < groupChunks) ? (winCount - pos) : groupChunks;
                const uint32_t evIdx = groupStep % numEvents;
                const TEventID ev = static_cast<TEventID>(evIdx);
                const uint32_t baseWord = evIdx * groupWords;

                WaitFlag<HardEvent::MTE3_MTE2>(ev);
                for (uint32_t k = 0U; k < cnt; ++k) {
                    const uint32_t packed = idxPtr[pos + k];
                    const uint32_t peer = packed >> 24;
                    const uint64_t byteOff = slotByteOffset + uint64_t(packed & 0x00FFFFFFU) * uint64_t(chunkBytes);
                    GlobalTensor<uint32_t> src;
                    src.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(localBases[peer] + byteOff));
                    DataCopy(temp[baseWord + k * chunkWords], src, chunkWords);
                }
                SetFlag<HardEvent::MTE2_MTE3>(ev);
                WaitFlag<HardEvent::MTE2_MTE3>(ev);
                for (uint32_t k = 0U; k < cnt; ++k) {
                    const uint32_t packed = idxPtr[pos + k];
                    const uint32_t peer = packed >> 24;
                    const uint64_t byteOff = slotByteOffset + uint64_t(packed & 0x00FFFFFFU) * uint64_t(chunkBytes);
                    GlobalTensor<uint32_t> dst;
                    dst.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(remoteBases[peer] + byteOff));
                    DataCopy(dst, temp[baseWord + k * chunkWords], chunkWords);
                }
                SetFlag<HardEvent::MTE3_MTE2>(ev);
                ++groupStep;
            }
        }
        const uint64_t submitDoneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        for (uint32_t s = 0U; s < numEvents; ++s) {
            WaitFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
        }
        Sync<HardEvent::MTE3_S>();
        const uint64_t endCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        WriteTiming(timings, blockIdx, startCycle, submitDoneCycle, endCycle, q.role, totalTasks);
    } else {
        constexpr uint32_t kNumSlots = 2U;
        constexpr uint32_t kSlotWords = kMaxTileBytes / sizeof(uint32_t);
        for (uint32_t s = 0U; s < kNumSlots; ++s) {
            SetFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
        }
        uint32_t step = 0U;
        for (uint32_t winStart = 0U; winStart < totalTasks; winStart += kIdxWinWords) {
            const uint32_t winCount = (totalTasks - winStart < kIdxWinWords) ? (totalTasks - winStart) : kIdxWinWords;
            const uint32_t copyIdxWords = (winCount + 7U) & ~7U;
            GlobalTensor<uint32_t> gmIdx;
            gmIdx.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(
                indices + q.idxByteOffset + winStart * sizeof(uint32_t)));
            DataCopy(idxLocal, gmIdx, copyIdxWords);
            Sync<HardEvent::MTE2_S>();

            for (uint32_t pos = 0U; pos < winCount; ++pos) {
                const uint32_t packed = idxPtr[pos];
                const uint32_t peer = packed >> 24;
                const uint64_t byteOff = slotByteOffset + uint64_t(packed & 0x00FFFFFFU) * uint64_t(chunkBytes);
                const uint64_t srcBase = localBases[peer] + byteOff;
                const uint64_t dstBase = remoteBases[peer] + byteOff;
                for (uint32_t off = 0U; off < chunkBytes; off += kMaxTileBytes) {
                    const uint32_t piece = (chunkBytes - off < kMaxTileBytes) ? (chunkBytes - off) : kMaxTileBytes;
                    const uint32_t idx = step % kNumSlots;
                    const TEventID ev = static_cast<TEventID>(idx);
                    auto buffer = temp[idx * kSlotWords];
                    GlobalTensor<uint32_t> src, dst;
                    src.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(srcBase + off));
                    dst.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(dstBase + off));
                    WaitFlag<HardEvent::MTE3_MTE2>(ev);
                    DataCopy(buffer, src, piece / sizeof(uint32_t));
                    SetFlag<HardEvent::MTE2_MTE3>(ev);
                    WaitFlag<HardEvent::MTE2_MTE3>(ev);
                    DataCopy(dst, buffer, piece / sizeof(uint32_t));
                    SetFlag<HardEvent::MTE3_MTE2>(ev);
                    ++step;
                }
            }
        }
        const uint64_t submitDoneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        for (uint32_t s = 0U; s < kNumSlots; ++s) {
            WaitFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
        }
        Sync<HardEvent::MTE3_S>();
        const uint64_t endCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        WriteTiming(timings, blockIdx, startCycle, submitDoneCycle, endCycle, q.role, totalTasks);
    }
}

} // namespace ClosScaleBench

extern "C" __global__ __aicore__ void clos_scale_mix_write(
    GM_ADDR cores, GM_ADDR batches, GM_ADDR indices, GM_ADDR peerTables, GM_ADDR timings)
{
    const uint32_t blockIdx = static_cast<uint32_t>(AscendC::GetBlockIdx());
    const auto &q = reinterpret_cast<const __gm__ ClosScaleBench::CoreDesc *>(cores)[blockIdx];
    if (q.role == ClosScaleBench::kRoleMem) {
        ClosScaleBench::RunMemCore(q, indices, peerTables, timings, blockIdx);
    } else if (q.role == ClosScaleBench::kRoleUrmaSix || q.role == ClosScaleBench::kRoleUrmaTwo) {
        const auto *bt = reinterpret_cast<const __gm__ ClosScaleBench::Batch *>(batches) + q.firstBatch;
        ClosScaleBench::RunUrmaCore(q, bt, indices, peerTables, timings, blockIdx);
    } else {
        ClosScaleBench::WriteTiming(timings, blockIdx, 0, 0, 0, ClosScaleBench::kRoleIdle, 0);
    }
}
