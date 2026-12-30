/* Copyright (c) 2026 TileXR Project.
 * Split-core AIV kernel for P2P CLOS URMA + MEM concurrent send.
 * - URMA cores (1 core = 1 QP): 2-stage double-buffered MTE2 -> SIMT WQE build -> MTE3 -> Doorbell + tail CQE drain.
 * - MEM cores (default 32 cores): dynamic multi-slot pipelined MTE2 -> MTE3 (up to 128 KiB UB, 8/4/2 slots or 64 KiB tiles).
 * - Every core records start/submitDone/end system cycles via uncached st_dev to GM.
 */
#include "abi.h"
#include "kernel_operator.h"
#include "simt_api/device_functions.h"
#include <tilexr/comm/udma/device/api.h>

using namespace AscendC;

namespace ClosP2pBench {

__simt_callee__ inline uint64_t Join(uint32_t lo, uint32_t hi)
{
    return uint64_t(lo) | (uint64_t(hi) << 32);
}

template <uint32_t Opcode>
__simt_vf__ __aicore__ LAUNCH_BOUND(kFanoutThreads) inline void BuildSingleSimt(
    __ubuf__ uint64_t *out, __ubuf__ const uint32_t *meta, uint32_t count, uint32_t pitch)
{
    for (uint32_t task = threadIdx.x; task < count; task += kFanoutThreads) {
        const auto *col = meta + task;
        auto *wqe = out + col[OutWord * pitch] / 2;
        wqe[0] = Join(col[Head * pitch] | col[Control * pitch],
            col[TargetHint * pitch] | (Opcode << 8));
        wqe[1] = Join(col[Tp * pitch] | (1U << 24), col[Segment * pitch]);
        wqe[2] = Join(col[Eid0 * pitch], col[Eid1 * pitch]);
        wqe[3] = Join(col[Eid2 * pitch], col[Eid3 * pitch]);
        wqe[4] = uint64_t(col[RemoteToken * pitch]);
        wqe[5] = Join(col[RemoteLo * pitch], col[RemoteHi * pitch]);
        wqe[6] = Join(col[Length * pitch], col[LocalToken * pitch]);
        wqe[7] = Join(col[LocalLo * pitch], col[LocalHi * pitch]);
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
    GM_ADDR columns, GM_ADDR timings, uint32_t blockIdx)
{
    constexpr uint32_t kOpcode = uint32_t(TileXR::UDMAOpcode::WRITE);
    constexpr uint32_t kStageMetaWords = ColumnCount * kMaxBatch + 64;
    constexpr uint32_t kStageWqeBytes = kMaxBatch * kBbBytes;

    TPipe pipe;
    TBuf<TPosition::VECCALC> metadata, descriptors;
    pipe.InitBuffer(metadata, 2 * kStageMetaWords * sizeof(uint32_t));
    pipe.InitBuffer(descriptors, 2 * kStageWqeBytes);
    auto data = metadata.Get<uint32_t>();
    auto output = descriptors.Get<uint8_t>();

    const uint32_t totalBatches = q.batches;
    if (totalBatches == 0U) {
        WriteTiming(timings, blockIdx, 0, 0, 0, q.role, 0);
        return;
    }

    const uint64_t startCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
    const uint64_t sqBase = q.sqBase;
    auto *doorbell = reinterpret_cast<__gm__ uint32_t *>(q.sqDoorbell);
    auto *metaBase = reinterpret_cast<__ubuf__ uint32_t *>(data.GetPhyAddr());
    auto *wqeBase = reinterpret_cast<__ubuf__ uint8_t *>(output.GetPhyAddr());
    uint32_t totalWqes = 0U;

    // Batch 0
    {
        const auto &b0 = bt[0];
        totalWqes += b0.count;
        GlobalTensor<uint32_t> source;
        source.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(columns + b0.columnsOffset));
        DataCopy(data[0], source, b0.pitch * ColumnCount);
        SetFlag<HardEvent::MTE2_V>(EVENT_ID0);
        WaitFlag<HardEvent::MTE2_V>(EVENT_ID0);
        AscendC::Simt::VF_CALL<BuildSingleSimt<kOpcode>>(AscendC::Simt::Dim3{kFanoutThreads, 1, 1},
            reinterpret_cast<__ubuf__ uint64_t *>(wqeBase), metaBase, b0.count, b0.pitch);
        SetFlag<HardEvent::V_MTE3>(EVENT_ID0);
        WaitFlag<HardEvent::V_MTE3>(EVENT_ID0);
        IssueBatchMte3(output, sqBase, b0, 0U, kStageWqeBytes);
        SetFlag<HardEvent::MTE3_S>(EVENT_ID0);
    }

    // 2-stage double-buffered pipeline for batches 1 .. totalBatches - 1
    for (uint32_t batch = 1U; batch < totalBatches; ++batch) {
        const uint32_t cur = batch & 1U;
        const uint32_t prev = cur ^ 1U;
        const event_t curEvt = cur ? EVENT_ID1 : EVENT_ID0;
        const event_t prevEvt = prev ? EVENT_ID1 : EVENT_ID0;
        const auto &b = bt[batch];
        totalWqes += b.count;

        GlobalTensor<uint32_t> source;
        source.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(columns + b.columnsOffset));
        DataCopy(data[cur * kStageMetaWords], source, b.pitch * ColumnCount);
        SetFlag<HardEvent::MTE2_V>(curEvt);
        WaitFlag<HardEvent::MTE2_V>(curEvt);
        AscendC::Simt::VF_CALL<BuildSingleSimt<kOpcode>>(AscendC::Simt::Dim3{kFanoutThreads, 1, 1},
            reinterpret_cast<__ubuf__ uint64_t *>(wqeBase + cur * kStageWqeBytes),
            metaBase + cur * kStageMetaWords, b.count, b.pitch);
        SetFlag<HardEvent::V_MTE3>(curEvt);

        WaitFlag<HardEvent::MTE3_S>(prevEvt);
        st_dev(bt[batch - 1U].finalHead, doorbell, 0);

        WaitFlag<HardEvent::V_MTE3>(curEvt);
        IssueBatchMte3(output, sqBase, b, cur, kStageWqeBytes);
        SetFlag<HardEvent::MTE3_S>(curEvt);
    }

    const event_t lastEvt = ((totalBatches - 1U) & 1U) ? EVENT_ID1 : EVENT_ID0;
    WaitFlag<HardEvent::MTE3_S>(lastEvt);
    st_dev(bt[totalBatches - 1U].finalHead, doorbell, 0);
    const uint64_t submitDoneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());

    DrainCq(q);
    const uint64_t endCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
    WriteTiming(timings, blockIdx, startCycle, submitDoneCycle, endCycle, q.role, totalWqes);
}

__aicore__ inline void RunMemCore(const __gm__ CoreDesc &q, GM_ADDR columns,
    GM_ADDR timings, uint32_t blockIdx)
{
    constexpr uint32_t kScratchBytes = 128U * 1024U; // 128 KiB UB scratch
    constexpr uint32_t kMaxTileBytes = 64U * 1024U;  // 64 KiB max tile so ping-pong (2 slots) always fits

    TPipe pipe;
    TBuf<TPosition::VECCALC> scratch;
    pipe.InitBuffer(scratch, kScratchBytes);
    auto temp = scratch.Get<uint32_t>();

    const uint32_t taskCount = q.memCount;
    if (taskCount == 0U) {
        WriteTiming(timings, blockIdx, 0, 0, 0, q.role, 0);
        return;
    }

    const auto *tasks = reinterpret_cast<const __gm__ MemTask *>(columns + q.memOffset);
    const uint32_t firstBytes = tasks[0].bytes;
    uint32_t slotBytes = firstBytes < kMaxTileBytes ? ((firstBytes + 31U) & ~31U) : kMaxTileBytes;
    if (slotBytes < 32U) {
        slotBytes = 32U;
    }
    uint32_t numSlots = kScratchBytes / slotBytes;
    if (numSlots > 8U) {
        numSlots = 8U;
    }
    if (numSlots == 0U) {
        numSlots = 1U;
    }
    const uint32_t slotWords = slotBytes / sizeof(uint32_t);

    const uint64_t startCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
    for (uint32_t s = 0U; s < numSlots; ++s) {
        SetFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
    }

    uint32_t step = 0U;
    for (uint32_t i = 0U; i < taskCount; ++i) {
        const uint64_t srcBase = tasks[i].src;
        const uint64_t dstBase = tasks[i].dst;
        const uint32_t totalBytes = tasks[i].bytes;
        for (uint32_t off = 0U; off < totalBytes; off += slotBytes) {
            const uint32_t piece = (totalBytes - off < slotBytes) ? (totalBytes - off) : slotBytes;
            const uint32_t idx = step % numSlots;
            const TEventID ev = static_cast<TEventID>(idx);
            auto buffer = temp[idx * slotWords];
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
    const uint64_t submitDoneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());

    for (uint32_t s = 0U; s < numSlots; ++s) {
        WaitFlag<HardEvent::MTE3_MTE2>(static_cast<TEventID>(s));
    }
    Sync<HardEvent::MTE3_S>();
    const uint64_t endCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
    WriteTiming(timings, blockIdx, startCycle, submitDoneCycle, endCycle, q.role, taskCount);
}

} // namespace ClosP2pBench

extern "C" __global__ __aicore__ void clos_p2p_mix_write(
    GM_ADDR cores, GM_ADDR batches, GM_ADDR columns, GM_ADDR timings)
{
    const uint32_t blockIdx = static_cast<uint32_t>(AscendC::GetBlockIdx());
    const auto &q = reinterpret_cast<const __gm__ ClosP2pBench::CoreDesc *>(cores)[blockIdx];
    if (q.role == ClosP2pBench::kRoleMem) {
        ClosP2pBench::RunMemCore(q, columns, timings, blockIdx);
    } else if (q.role == ClosP2pBench::kRoleUrmaSix || q.role == ClosP2pBench::kRoleUrmaTwo) {
        const auto *bt = reinterpret_cast<const __gm__ ClosP2pBench::Batch *>(batches) + q.firstBatch;
        ClosP2pBench::RunUrmaCore(q, bt, columns, timings, blockIdx);
    } else {
        ClosP2pBench::WriteTiming(timings, blockIdx, 0, 0, 0, ClosP2pBench::kRoleIdle, 0);
    }
}
