/*
 * Ascend950DT 6-step SDMA benchmark kernel.
 * Single shared 64 KiB UB buffer inside sdma_bench_kernel prevents EE1017.
 */

#ifndef PTO_NPU_TPREFETCH_ASYNC_HPP
#define PTO_NPU_TPREFETCH_ASYNC_HPP
#endif

#include "kernel_operator.h"
#include "tilexr_sdma.h"

namespace {

struct SDMABatchCopy {
    uint64_t dst;
    uint64_t src;
    uint32_t bytes;
    uint32_t reserved;
};
static_assert(sizeof(SDMABatchCopy) == 24U, "batch descriptor ABI");

constexpr uint32_t kMaxBatchSqes = 512U;
constexpr uint64_t kScratchStride = 4096ULL;
constexpr uint64_t kFlagTrace = 1ULL;

__aicore__ inline void CleanGmRange(__gm__ uint8_t* ptr, uint64_t bytes)
{
    if (ptr == nullptr || bytes == 0ULL) {
        return;
    }
    const uint64_t rawStart = reinterpret_cast<uint64_t>(ptr);
    const uint64_t start = rawStart & ~63ULL;
    const uint64_t end = (rawStart + bytes + 63ULL) & ~63ULL;
    pipe_barrier(PIPE_ALL);
    for (uint64_t addr = start; addr < end; addr += 64ULL) {
        TileXR::detail::A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(addr));
    }
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}

__aicore__ inline bool BatchWait(
    __gm__ TileXR::detail::A5SdmaCompletionLine* line,
    uint32_t generation)
{
    const uint64_t begin = static_cast<uint64_t>(AscendC::GetSystemCycle());
    while (TileXR::detail::A5SdmaReadCompletion(line) != generation) {
        if (static_cast<uint64_t>(AscendC::GetSystemCycle()) - begin >=
            TileXR::detail::TILEXR_SDMA_A5_WAIT_TIMEOUT_CYCLES) {
            return false;
        }
    }
    dsb(DSB_DDR);
    return true;
}

__aicore__ inline void BatchBuild(
    __ubuf__ uint32_t* words,
    uint32_t streamId,
    uint32_t taskId,
    uint64_t src,
    uint64_t dst,
    uint32_t bytes)
{
    for (uint32_t i = 0U; i < 16U; ++i) {
        words[i] = 0U;
    }
    __ubuf__ TileXR::detail::A5SdmaSqe* sqe =
        reinterpret_cast<__ubuf__ TileXR::detail::A5SdmaSqe*>(words);
    sqe->typeLockUnlock = static_cast<uint8_t>(TileXR::detail::TILEXR_SDMA_A5_SQE_TYPE);
    sqe->rtStreamId = static_cast<uint16_t>(streamId);
    sqe->taskId = static_cast<uint16_t>(taskId);
    sqe->kernelCredit = static_cast<uint8_t>(TileXR::detail::TILEXR_SDMA_A5_KERNEL_CREDIT);
    sqe->transferFlags = 0xF00U;
    sqe->mpamFlags = static_cast<uint8_t>(TileXR::detail::TILEXR_SDMA_A5_QOS << 3U);
    sqe->srcAddressLow = static_cast<uint32_t>(src & 0xFFFFFFFFULL);
    sqe->srcAddressHigh = static_cast<uint32_t>(src >> 32U);
    sqe->dstAddressLow = static_cast<uint32_t>(dst & 0xFFFFFFFFULL);
    sqe->dstAddressHigh = static_cast<uint32_t>(dst >> 32U);
    sqe->length = bytes;
}

// Odd SQ depths (2049 on Ascend950DT) wrap mid-batch; split only at ring end.
__aicore__ inline void BatchPublish(
    __gm__ uint32_t* sq,
    __ubuf__ uint32_t* ub,
    uint32_t tail,
    uint32_t depth,
    uint32_t entries)
{
    const uint32_t first = entries < depth - tail ? entries : depth - tail;
    set_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    wait_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    copy_ubuf_to_gm_align_v2(
        sq + static_cast<uint64_t>(tail) * 16ULL, ub, 0, 1, first * 64U, 0, 0, 0);
    if (entries > first) {
        copy_ubuf_to_gm_align_v2(
            sq, ub + static_cast<uint64_t>(first) * 16ULL, 0, 1,
            (entries - first) * 64U, 0, 0, 0);
    }
    set_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    wait_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    dsb(DSB_DDR);
}

__aicore__ inline uint64_t RunSinglePacket(
    __gm__ uint8_t* workspaceGM,
    __gm__ const SDMABatchCopy* reqsBase,
    __gm__ TileXR::SDMASubmitTrace* traceBase,
    uint32_t bid,
    uint32_t channels,
    uint32_t aivCount,
    uint32_t perChannel,
    bool enableTrace,
    __gm__ uint64_t* s)
{
    __gm__ TileXR::detail::A5SdmaWorkspace* ws =
        reinterpret_cast<__gm__ TileXR::detail::A5SdmaWorkspace*>(workspaceGM);
    if (!TileXR::detail::A5SdmaWorkspaceValid(ws) || channels == 0U ||
        aivCount == 0U || perChannel == 0U) {
        return 1ULL;
    }
    uint64_t totalPkts = 0ULL;
    uint64_t totalSqes = 0ULL;
    uint64_t totalDoorbells = 0ULL;
    uint32_t lastTail = 0U;
    uint32_t lastDepth = 0U;
    uint32_t lastGen = 0U;
    uint64_t lastSqMod = 0ULL;

    const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
    for (uint32_t ch = bid; ch < channels; ch += aivCount) {
        if (!TileXR::detail::A5SdmaChannelValid(ch)) {
            return 1ULL;
        }
        __gm__ TileXR::detail::A5SdmaChannel* c = &ws->channels[ch];
        lastDepth = c->depth;
        lastSqMod = c->sqBase & 4095ULL;
        const uint64_t baseIdx = static_cast<uint64_t>(ch) * perChannel;
        for (uint32_t p = 0U; p < perChannel; ++p) {
            __gm__ const SDMABatchCopy* req = reqsBase + baseIdx + p;
            if (!req->src || !req->dst || !req->bytes || req->reserved) {
                return 3ULL;
            }
            TileXR::SDMASubmitTrace localTr {};
            TileXR::SDMASubmitTrace* trPtr = (enableTrace && traceBase != nullptr) ? &localTr : nullptr;
            const uint64_t ev = TileXR::detail::A5SdmaCopyNbi(
                workspaceGM,
                reinterpret_cast<__gm__ uint8_t*>(req->dst),
                reinterpret_cast<__gm__ uint8_t*>(req->src),
                static_cast<uint64_t>(req->bytes),
                ch,
                trPtr);
            if (ev == 0ULL) {
                return 4ULL;
            }
            if (trPtr != nullptr) {
                __gm__ TileXR::SDMASubmitTrace* dstTr = traceBase + baseIdx + p;
                dstTr->prepareBegin = localTr.prepareBegin;
                dstTr->prepareEnd = localTr.prepareEnd;
                dstTr->cacheCleanBegin = localTr.cacheCleanBegin;
                dstTr->cacheCleanEnd = localTr.cacheCleanEnd;
                dstTr->dsbBegin = localTr.dsbBegin;
                dstTr->dsbEnd = localTr.dsbEnd;
                dstTr->doorbellBegin = localTr.doorbellBegin;
                dstTr->doorbellEnd = localTr.doorbellEnd;
                dstTr->head = localTr.head;
                dstTr->tail = localTr.tail;
                dstTr->newTail = localTr.newTail;
                dstTr->depth = localTr.depth;
                dstTr->generation = localTr.generation;
            }
            if (!TileXR::detail::A5SdmaWaitEvent(workspaceGM, ev, ch)) {
                return 5ULL;
            }
            ++totalPkts;
            totalSqes += 2ULL;
            ++totalDoorbells;
        }
        lastTail = c->tail;
        lastGen = c->generation;
        if (enableTrace && traceBase != nullptr) {
            CleanGmRange(
                reinterpret_cast<__gm__ uint8_t*>(traceBase + baseIdx),
                static_cast<uint64_t>(perChannel) * sizeof(TileXR::SDMASubmitTrace));
        }
    }
    const uint64_t tEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());
    s[1] = tStart;
    s[2] = tEnd;
    s[3] = tEnd;
    s[4] = totalSqes;
    s[5] = totalDoorbells;
    s[6] = totalPkts;
    s[7] = lastTail;
    s[8] = lastDepth;
    s[9] = lastGen;
    s[10] = totalPkts;
    s[11] = lastSqMod;
    return 0ULL;
}

__aicore__ inline uint64_t FinishChannel(
    __gm__ TileXR::detail::A5SdmaChannel* ch,
    uint32_t generation,
    uint32_t task,
    uint32_t tail)
{
    ch->generation = generation;
    ch->taskId = task;
    ch->head = tail;
    ch->tail = tail;
    TileXR::detail::A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch));
    TileXR::detail::A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch) + 64U);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    return AscendC::AtomicCas<uint32_t>(&ch->outstanding, 1U, 0U) == 1U ? 0ULL : 5ULL;
}

__aicore__ inline uint64_t RunBatchWindow(
    __ubuf__ uint32_t* ubBuf,
    __gm__ uint8_t* workspaceGM,
    __gm__ uint8_t* scratchGM,
    __gm__ const SDMABatchCopy* reqs,
    uint32_t chIdx,
    uint32_t count,
    uint32_t batchSqes,
    uint32_t window,
    __gm__ uint64_t* s)
{
    using namespace TileXR::detail;
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspaceGM);
    if (!A5SdmaWorkspaceValid(ws) || !A5SdmaChannelValid(chIdx) || !scratchGM ||
        (reinterpret_cast<uint64_t>(scratchGM) & 63ULL) || !reqs || !count ||
        batchSqes < 2U || batchSqes > kMaxBatchSqes || !window || window > 2U) {
        return 1ULL;
    }
    __gm__ A5SdmaChannel* ch = &ws->channels[chIdx];
    if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4U ||
        ch->streamId > 0xFFFFU || ch->depth <= batchSqes * window ||
        ch->tail >= ch->depth || ch->head != ch->tail ||
        AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) {
        return 2ULL;
    }

    __gm__ A5SdmaCompletionLine* lines =
        reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratchGM + chIdx * kScratchStride);
    uint32_t expected[2] = {0U, 0U};
    uint32_t issued = 0U;
    uint32_t retired = 0U;
    uint32_t offset = 0U;
    uint32_t tail = ch->tail;
    uint32_t task = ch->taskId;
    uint32_t generation = ch->generation;
    const uint32_t startGen = generation;
    const uint32_t depth = ch->depth;
    const uint32_t stream = ch->streamId;
    const uint64_t doorbell = ch->rtsqAddress;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    uint64_t totalSqes = 0ULL;
    uint64_t totalDoorbells = 0ULL;

    const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
    uint64_t tIssueEnd = tStart;
    while (offset < count || retired < issued) {
        if (issued - retired == window || offset == count) {
            const uint32_t slot = retired % window;
            if (!BatchWait(lines + 2U * slot + 1U, expected[slot])) {
                return 4ULL;
            }
            ++retired;
            continue;
        }
        const uint32_t slot = issued % window;
        __ubuf__ uint32_t* ub = ubBuf + static_cast<uint64_t>(slot) * kMaxBatchSqes * 16ULL;
        const uint32_t n = count - offset < batchSqes - 1U ? count - offset : batchSqes - 1U;
        for (uint32_t i = 0U; i < n; ++i) {
            __gm__ const SDMABatchCopy* req = reqs + offset + i;
            if (!req->src || !req->dst || !req->bytes || req->reserved ||
                req->src > UINT64_MAX - req->bytes || req->dst > UINT64_MAX - req->bytes) {
                return 3ULL;
            }
            BatchBuild(ub + i * 16U, stream, task + i, req->src, req->dst, req->bytes);
        }

        generation = A5SdmaNextGeneration(generation);
        expected[slot] = generation;
        __gm__ A5SdmaCompletionLine* payload = lines + 2U * slot;
        __gm__ A5SdmaCompletionLine* record = payload + 1U;
        payload->generation = generation;
        record->generation = 0U;
        pipe_barrier(PIPE_ALL);
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(payload));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(record));
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        BatchBuild(
            ub + n * 16U, stream, task + n,
            reinterpret_cast<uint64_t>(payload),
            reinterpret_cast<uint64_t>(record),
            TILEXR_SDMA_A5_COMPLETION_BYTES);
        BatchPublish(sq, ub, tail, depth, n + 1U);
        tail = static_cast<uint32_t>((static_cast<uint64_t>(tail) + n + 1ULL) % depth);
        A5SdmaRingDoorbell(doorbell, tail);
        task = (task + n + 1U) & 0xFFFFU;
        offset += n;
        ++issued;
        totalSqes += static_cast<uint64_t>(n + 1U);
        ++totalDoorbells;
        if (offset == count) {
            tIssueEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());
        }
    }
    const uint64_t tEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());

    s[1] = tStart;
    s[2] = tIssueEnd;
    s[3] = tEnd;
    s[4] = totalSqes;
    s[5] = totalDoorbells;
    s[6] = count;
    s[7] = tail;
    s[8] = depth;
    s[9] = generation;
    s[10] = issued;
    s[11] = ch->sqBase & 4095ULL;
    s[12] = startGen;
    return FinishChannel(ch, generation, task, tail);
}

__aicore__ inline uint64_t RunFinalWaitPerBatch(
    __ubuf__ uint32_t* ubBuf,
    __gm__ uint8_t* workspaceGM,
    __gm__ uint8_t* scratchGM,
    __gm__ const SDMABatchCopy* reqs,
    uint32_t chIdx,
    uint32_t count,
    uint32_t batchSqes,
    __gm__ uint64_t* s)
{
    using namespace TileXR::detail;
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspaceGM);
    if (!A5SdmaWorkspaceValid(ws) || !A5SdmaChannelValid(chIdx) || !scratchGM ||
        (reinterpret_cast<uint64_t>(scratchGM) & 63ULL) || !reqs || !count ||
        batchSqes < 2U || batchSqes > kMaxBatchSqes) {
        return 1ULL;
    }
    const uint32_t batchData = batchSqes - 1U;
    const uint32_t numBatches = (count + batchData - 1U) / batchData;
    __gm__ A5SdmaChannel* ch = &ws->channels[chIdx];
    if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4U ||
        ch->streamId > 0xFFFFU ||
        static_cast<uint64_t>(count) + numBatches + 2ULL >= ch->depth ||
        static_cast<uint64_t>(numBatches) * 128ULL > kScratchStride ||
        ch->tail >= ch->depth || ch->head != ch->tail ||
        AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) {
        return 2ULL;
    }

    __gm__ A5SdmaCompletionLine* lines =
        reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratchGM + chIdx * kScratchStride);
    uint32_t offset = 0U;
    uint32_t tail = ch->tail;
    uint32_t task = ch->taskId;
    uint32_t generation = ch->generation;
    const uint32_t startGen = generation;
    const uint32_t depth = ch->depth;
    const uint32_t stream = ch->streamId;
    const uint64_t doorbell = ch->rtsqAddress;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    uint64_t totalSqes = 0ULL;

    const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
    for (uint32_t b = 0U; b < numBatches; ++b) {
        __ubuf__ uint32_t* ub = ubBuf + static_cast<uint64_t>(b & 1U) * kMaxBatchSqes * 16ULL;
        const uint32_t n = count - offset < batchData ? count - offset : batchData;
        for (uint32_t i = 0U; i < n; ++i) {
            __gm__ const SDMABatchCopy* req = reqs + offset + i;
            if (!req->src || !req->dst || !req->bytes || req->reserved ||
                req->src > UINT64_MAX - req->bytes || req->dst > UINT64_MAX - req->bytes) {
                return 3ULL;
            }
            BatchBuild(ub + i * 16U, stream, task + i, req->src, req->dst, req->bytes);
        }
        generation = A5SdmaNextGeneration(generation);
        __gm__ A5SdmaCompletionLine* payload = lines + 2U * b;
        __gm__ A5SdmaCompletionLine* record = payload + 1U;
        payload->generation = generation;
        record->generation = 0U;
        pipe_barrier(PIPE_ALL);
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(payload));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(record));
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        BatchBuild(
            ub + n * 16U, stream, task + n,
            reinterpret_cast<uint64_t>(payload),
            reinterpret_cast<uint64_t>(record),
            TILEXR_SDMA_A5_COMPLETION_BYTES);
        BatchPublish(sq, ub, tail, depth, n + 1U);
        tail = static_cast<uint32_t>((static_cast<uint64_t>(tail) + n + 1ULL) % depth);
        A5SdmaRingDoorbell(doorbell, tail);
        task = (task + n + 1U) & 0xFFFFU;
        offset += n;
        totalSqes += static_cast<uint64_t>(n + 1U);
    }
    const uint64_t tIssueEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());

    // Wait strictly once on the last FIFO completion marker.
    if (!BatchWait(lines + 2U * (numBatches - 1U) + 1U, generation)) {
        return 4ULL;
    }
    const uint64_t tEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());

    s[1] = tStart;
    s[2] = tIssueEnd;
    s[3] = tEnd;
    s[4] = totalSqes;
    s[5] = numBatches;
    s[6] = count;
    s[7] = tail;
    s[8] = depth;
    s[9] = generation;
    s[10] = numBatches;
    s[11] = ch->sqBase & 4095ULL;
    s[12] = startGen;
    return FinishChannel(ch, generation, task, tail);
}

__aicore__ inline uint64_t RunFinalWaitSingleTail(
    __ubuf__ uint32_t* ubBuf,
    __gm__ uint8_t* workspaceGM,
    __gm__ uint8_t* scratchGM,
    __gm__ const SDMABatchCopy* reqs,
    uint32_t chIdx,
    uint32_t count,
    uint32_t batchSqes,
    __gm__ uint64_t* s)
{
    using namespace TileXR::detail;
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspaceGM);
    if (!A5SdmaWorkspaceValid(ws) || !A5SdmaChannelValid(chIdx) || !scratchGM ||
        (reinterpret_cast<uint64_t>(scratchGM) & 63ULL) || !reqs || !count ||
        batchSqes < 2U || batchSqes > kMaxBatchSqes) {
        return 1ULL;
    }
    const uint32_t chunkMax = batchSqes - 1U;
    __gm__ A5SdmaChannel* ch = &ws->channels[chIdx];
    if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4U ||
        ch->streamId > 0xFFFFU || static_cast<uint64_t>(count) + 3ULL >= ch->depth ||
        ch->tail >= ch->depth || ch->head != ch->tail ||
        AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) {
        return 2ULL;
    }

    __gm__ A5SdmaCompletionLine* lines =
        reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratchGM + chIdx * kScratchStride);
    uint32_t offset = 0U;
    uint32_t chunkIdx = 0U;
    uint32_t tail = ch->tail;
    uint32_t task = ch->taskId;
    uint32_t generation = ch->generation;
    const uint32_t startGen = generation;
    const uint32_t depth = ch->depth;
    const uint32_t stream = ch->streamId;
    const uint64_t doorbell = ch->rtsqAddress;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    uint64_t totalSqes = 0ULL;

    const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
    while (offset < count) {
        __ubuf__ uint32_t* ub =
            ubBuf + static_cast<uint64_t>(chunkIdx & 1U) * kMaxBatchSqes * 16ULL;
        const uint32_t n = count - offset < chunkMax ? count - offset : chunkMax;
        for (uint32_t i = 0U; i < n; ++i) {
            __gm__ const SDMABatchCopy* req = reqs + offset + i;
            if (!req->src || !req->dst || !req->bytes || req->reserved ||
                req->src > UINT64_MAX - req->bytes || req->dst > UINT64_MAX - req->bytes) {
                return 3ULL;
            }
            BatchBuild(ub + i * 16U, stream, task + i, req->src, req->dst, req->bytes);
        }
        const bool isLast = (offset + n == count);
        uint32_t entries = n;
        if (isLast) {
            generation = A5SdmaNextGeneration(generation);
            __gm__ A5SdmaCompletionLine* payload = lines;
            __gm__ A5SdmaCompletionLine* record = lines + 1U;
            payload->generation = generation;
            record->generation = 0U;
            pipe_barrier(PIPE_ALL);
            A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(payload));
            A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(record));
            pipe_barrier(PIPE_ALL);
            dsb(DSB_DDR);
            BatchBuild(
                ub + n * 16U, stream, task + n,
                reinterpret_cast<uint64_t>(payload),
                reinterpret_cast<uint64_t>(record),
                TILEXR_SDMA_A5_COMPLETION_BYTES);
            entries = n + 1U;
        }
        BatchPublish(sq, ub, tail, depth, entries);
        tail = static_cast<uint32_t>((static_cast<uint64_t>(tail) + entries) % depth);
        A5SdmaRingDoorbell(doorbell, tail);
        task = (task + entries) & 0xFFFFU;
        offset += n;
        ++chunkIdx;
        totalSqes += static_cast<uint64_t>(entries);
    }
    const uint64_t tIssueEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());

    if (!BatchWait(lines + 1U, generation)) {
        return 4ULL;
    }
    const uint64_t tEnd = static_cast<uint64_t>(AscendC::GetSystemCycle());

    s[1] = tStart;
    s[2] = tIssueEnd;
    s[3] = tEnd;
    s[4] = totalSqes;
    s[5] = chunkIdx;
    s[6] = count;
    s[7] = tail;
    s[8] = depth;
    s[9] = generation;
    s[10] = chunkIdx;
    s[11] = ch->sqBase & 4095ULL;
    s[12] = startGen;
    return FinishChannel(ch, generation, task, tail);
}

} // namespace

extern "C" __global__ __aicore__ void sdma_bench_kernel(
    GM_ADDR workspaceGM,
    GM_ADDR scratchGM,
    GM_ADDR reqsGM,
    GM_ADDR statsGM,
    GM_ADDR traceGM,
    uint64_t channels,
    uint64_t aivCount,
    uint64_t perChannel,
    uint64_t mode,
    uint64_t batchSqes,
    uint64_t window,
    uint64_t flags)
{
    if ASCEND_IS_AIV {
        // Single shared 64 KiB UB allocation for all batch modes (guards EE1017).
        __ubuf__ uint32_t ubBuf[2U * kMaxBatchSqes * 16U];

        const uint32_t bid = static_cast<uint32_t>(AscendC::GetBlockIdx());
        if (bid >= static_cast<uint32_t>(aivCount)) {
            return;
        }
        __gm__ uint64_t* s = reinterpret_cast<__gm__ uint64_t*>(statsGM) +
            static_cast<uint64_t>(bid) * 16ULL;
        for (uint32_t i = 0U; i < 16U; ++i) {
            s[i] = 0ULL;
        }
        s[0] = 99ULL;

        __gm__ const SDMABatchCopy* reqsBase =
            reinterpret_cast<__gm__ const SDMABatchCopy*>(reqsGM);
        uint64_t rc = 1ULL;
        if (mode == 0ULL) {
            __gm__ TileXR::SDMASubmitTrace* traceBase =
                reinterpret_cast<__gm__ TileXR::SDMASubmitTrace*>(traceGM);
            rc = RunSinglePacket(
                workspaceGM, reqsBase, traceBase, bid,
                static_cast<uint32_t>(channels),
                static_cast<uint32_t>(aivCount),
                static_cast<uint32_t>(perChannel),
                (flags & kFlagTrace) != 0ULL,
                s);
        } else if (bid < static_cast<uint32_t>(channels)) {
            __gm__ const SDMABatchCopy* chReqs =
                reqsBase + static_cast<uint64_t>(bid) * perChannel;
            if (mode == 1ULL) {
                rc = RunBatchWindow(
                    ubBuf, workspaceGM, scratchGM, chReqs, bid,
                    static_cast<uint32_t>(perChannel),
                    static_cast<uint32_t>(batchSqes),
                    static_cast<uint32_t>(window), s);
            } else if (mode == 2ULL) {
                rc = RunFinalWaitPerBatch(
                    ubBuf, workspaceGM, scratchGM, chReqs, bid,
                    static_cast<uint32_t>(perChannel),
                    static_cast<uint32_t>(batchSqes), s);
            } else if (mode == 3ULL) {
                rc = RunFinalWaitSingleTail(
                    ubBuf, workspaceGM, scratchGM, chReqs, bid,
                    static_cast<uint32_t>(perChannel),
                    static_cast<uint32_t>(batchSqes), s);
            } else {
                rc = 1ULL;
            }
        }
        s[0] = rc;
        CleanGmRange(reinterpret_cast<__gm__ uint8_t*>(s), 128ULL);
    }
}
