/*
 * Copyright (c) 2026 TileXR Project.
 */
#ifndef TILEXR_SDMA_DEVICE_BATCH_H
#define TILEXR_SDMA_DEVICE_BATCH_H

#include <tilexr/comm/sdma/a5_types.h>

namespace TileXR {

// Caller-owned immutable GM list. Only same-device, non-overlapping copies.
struct SDMABatchCopy {
    uint64_t dst;
    uint64_t src;
    uint32_t bytes;
    uint32_t reserved;
};
static_assert(sizeof(SDMABatchCopy) == 24, "batch descriptor ABI");

constexpr uint32_t SDMA_BATCH_SCRATCH_BYTES = 256U;
constexpr uint32_t SDMA_BATCH_MAX_SQES = 128U;

} // namespace TileXR

#if defined(__CCE__) && defined(__CCE_IS_AICORE__)
#include <tilexr/comm/sdma/device/a5.h>

namespace TileXR {
namespace detail {

// The two halves of scratch each hold a source and a completion cache line.
// Neither is reused until the corresponding generation has retired.
__aicore__ inline bool BatchWait(__gm__ A5SdmaCompletionLine* line, uint32_t generation)
{
    const uint64_t begin = AscendC::GetSystemCycle();
    while (A5SdmaReadCompletion(line) != generation) {
        if (AscendC::GetSystemCycle() - begin >= TILEXR_SDMA_A5_WAIT_TIMEOUT_CYCLES) {
            return false;
        }
    }
    dsb(DSB_DDR);
    return true;
}

__aicore__ inline void BatchBuild(__ubuf__ uint32_t* words, uint32_t streamId,
                                  uint32_t taskId, uint64_t src, uint64_t dst, uint32_t bytes)
{
    for (uint32_t i = 0; i < 16; ++i) {
        words[i] = 0U;
    }
    __ubuf__ A5SdmaSqe* sqe = reinterpret_cast<__ubuf__ A5SdmaSqe*>(words);
    sqe->typeLockUnlock = TILEXR_SDMA_A5_SQE_TYPE;
    sqe->rtStreamId = static_cast<uint16_t>(streamId);
    sqe->taskId = static_cast<uint16_t>(taskId);
    sqe->kernelCredit = TILEXR_SDMA_A5_KERNEL_CREDIT;
    sqe->transferFlags = 0xF00U;
    sqe->mpamFlags = static_cast<uint8_t>(TILEXR_SDMA_A5_QOS << 3U);
    sqe->srcAddressLow = static_cast<uint32_t>(src);
    sqe->srcAddressHigh = static_cast<uint32_t>(src >> 32U);
    sqe->dstAddressLow = static_cast<uint32_t>(dst);
    sqe->dstAddressHigh = static_cast<uint32_t>(dst >> 32U);
    sqe->length = bytes;
}

// A queue may have an odd depth (2049 on the measured A5). Split only
// at the physical end of the ring, then publish a single new tail.
__aicore__ inline void BatchPublish(__gm__ uint32_t* sq, __ubuf__ uint32_t* ub,
                                    uint32_t tail, uint32_t depth, uint32_t entries)
{
    const uint32_t first = entries < depth - tail ? entries : depth - tail;
    set_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    wait_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    copy_ubuf_to_gm_align_v2(sq + 16ULL * tail, ub, 0, 1, first * 64U, 0, 0, 0);
    if (entries > first) {
        copy_ubuf_to_gm_align_v2(sq, ub + first * 16U, 0, 1, (entries - first) * 64U, 0, 0, 0);
    }
    set_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    wait_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    dsb(DSB_DDR);
}

} // namespace detail

// Experimental synchronous A5 path. One AIV owns the channel and scratch.
// batchSqes includes the completion SQE. After any failure stop the stream
// and retire the runtime before freeing/reusing any device-visible storage.
__aicore__ inline uint32_t SDMACopyBatch(
    __gm__ uint8_t* workspace, uint32_t channel, __gm__ uint8_t* scratch,
    __gm__ const SDMABatchCopy* requests, uint32_t count, uint32_t batchSqes, uint32_t window)
{
    using namespace detail;
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspace);
    if (!A5SdmaWorkspaceValid(ws) || !A5SdmaChannelValid(channel) || !scratch ||
        (reinterpret_cast<uint64_t>(scratch) & 63U) || !requests || !count ||
        batchSqes < 2U || batchSqes > SDMA_BATCH_MAX_SQES || !window || window > 2U) {
        return 1U;
    }
    __gm__ A5SdmaChannel* ch = &ws->channels[channel];
    if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4U ||
        ch->streamId > 0xFFFFU || ch->depth <= batchSqes * window ||
        ch->tail >= ch->depth || ch->head != ch->tail ||
        AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) {
        return 2U;
    }

    __ubuf__ uint32_t buffers[2 * SDMA_BATCH_MAX_SQES * 16];
    __gm__ A5SdmaCompletionLine* lines = reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratch);
    uint32_t expected[2] = {0U, 0U};
    uint32_t issued = 0U;
    uint32_t retired = 0U;
    uint32_t offset = 0U;
    uint32_t tail = ch->tail;
    uint32_t task = ch->taskId;
    uint32_t generation = ch->generation;
    const uint32_t depth = ch->depth;
    const uint32_t stream = ch->streamId;
    const uint64_t doorbell = ch->rtsqAddress;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    while (offset < count || retired < issued) {
        if (issued - retired == window || offset == count) {
            const uint32_t slot = retired % window;
            if (!BatchWait(lines + 2U * slot + 1U, expected[slot])) {
                return 4U;
            }
            ++retired;
            continue;
        }
        const uint32_t slot = issued % window;
        __ubuf__ uint32_t* ub = buffers + slot * SDMA_BATCH_MAX_SQES * 16U;
        const uint32_t n = count - offset < batchSqes - 1U ? count - offset : batchSqes - 1U;
        for (uint32_t i = 0; i < n; ++i) {
            __gm__ const SDMABatchCopy* req = requests + offset + i;
            const uint64_t src = req->src;
            const uint64_t dst = req->dst;
            const uint32_t bytes = req->bytes;
            if (!src || !dst || !bytes || req->reserved ||
                src > UINT64_MAX - bytes || dst > UINT64_MAX - bytes) {
                return 3U;
            }
            BatchBuild(ub + i * 16U, stream, task + i, src, dst, bytes);
        }

        generation = A5SdmaNextGeneration(generation);
        expected[slot] = generation;
        __gm__ A5SdmaCompletionLine* payload = lines + 2U * slot;
        __gm__ A5SdmaCompletionLine* record = payload + 1;
        payload->generation = generation;
        record->generation = 0U;
        pipe_barrier(PIPE_ALL);
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(payload));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(record));
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        BatchBuild(ub + n * 16U, stream, task + n, reinterpret_cast<uint64_t>(payload),
                   reinterpret_cast<uint64_t>(record), TILEXR_SDMA_A5_COMPLETION_BYTES);
        BatchPublish(sq, ub, tail, depth, n + 1U);
        tail = static_cast<uint32_t>((static_cast<uint64_t>(tail) + n + 1U) % depth);
        A5SdmaRingDoorbell(doorbell, tail);
        task = (task + n + 1U) & 0xFFFFU;
        offset += n;
        ++issued;
    }

    ch->generation = generation;
    ch->taskId = task;
    ch->head = tail;
    ch->tail = tail;
    A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch));
    A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch) + 64U);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    return AscendC::AtomicCas<uint32_t>(&ch->outstanding, 1U, 0U) == 1U ? 0U : 5U;
}
} // namespace TileXR
#endif
#endif // TILEXR_SDMA_DEVICE_BATCH_H
