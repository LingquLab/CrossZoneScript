// Copyright (c) 2026 TileXR Project.
#pragma once
#include <tilexr/comm/sdma/device/batch.h>
#include "contract.h"

namespace rr32 {
using namespace TileXR::detail;
using TileXR::SDMABatchCopy;
constexpr uint32_t scratchBytes = TileXR::SDMA_BATCH_SCRATCH_BYTES;
static_assert(batch <= TileXR::SDMA_BATCH_MAX_SQES && scratchBytes == 256, "batch ABI");

struct Queue {
    uint32_t tail, task, generation, sent, done;
    uint32_t expected[window];
    uint64_t since[window];
};

// The two UB pages are private to this AIV. BatchPublish fences MTE3 before
// returning. Only the GM completion slots must survive until retirement.
__aicore__ inline bool Post(Queue& q, __gm__ A5SdmaChannel* ch,
                            __gm__ A5SdmaCompletionLine* lines,
                            __gm__ const SDMABatchCopy* req, __ubuf__ uint32_t* buffers)
{
    const uint32_t slot = q.sent % window;
    __ubuf__ uint32_t* ub = buffers + slot * batch * 16U;
    const uint32_t offset = q.sent * capacity;
    const uint32_t left = perChannel - offset;
    const uint32_t n = left < capacity ? left : capacity;
    const uint32_t stream = ch->streamId;
    for (uint32_t i = 0; i < n; ++i) {
        __gm__ const SDMABatchCopy* r = req + offset + i;
        const uint64_t src = r->src, dst = r->dst;
        if (!src || !dst || r->reserved || r->bytes != bytes ||
            src > UINT64_MAX - bytes || dst > UINT64_MAX - bytes) return false;
        BatchBuild(ub + 16U * i, stream, q.task + i, src, dst, bytes);
    }
    q.generation = A5SdmaNextGeneration(q.generation);
    q.expected[slot] = q.generation;
    __gm__ A5SdmaCompletionLine* marker = lines + 2U * slot;
    marker->generation = q.generation;
    marker[1].generation = 0;
    pipe_barrier(PIPE_ALL);
    A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(marker));
    A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(marker + 1));
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    BatchBuild(ub + 16U * n, stream, q.task + n, reinterpret_cast<uint64_t>(marker),
               reinterpret_cast<uint64_t>(marker + 1), TILEXR_SDMA_A5_COMPLETION_BYTES);
    const uint32_t depth = ch->depth;
    BatchPublish(reinterpret_cast<__gm__ uint32_t*>(ch->sqBase), ub, q.tail, depth, n + 1);
    q.tail = static_cast<uint32_t>((static_cast<uint64_t>(q.tail) + n + 1) % depth);
    A5SdmaRingDoorbell(ch->rtsqAddress, q.tail);
    q.since[slot] = AscendC::GetSystemCycle();
    q.task = (q.task + n + 1) & 0xffffU;
    ++q.sent;
    return true;
}

// Fresh queues only. Fail closed after acquisition: on any error, stop the
// experiment and retain all device-visible resources until teardown.
__aicore__ inline uint32_t Run(__gm__ uint8_t* workspace, __gm__ uint8_t* scratch,
                               __gm__ const SDMABatchCopy* requests,
                               uint32_t worker, uint32_t workers, Sample& sample)
{
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspace);
    if (!Valid(workers, false) || worker >= workers || !A5SdmaWorkspaceValid(ws) ||
        !scratch || (reinterpret_cast<uint64_t>(scratch) & 63U) || !requests) return 1;
    const uint32_t count = channels / workers, begin = worker * count;
    sample.worker = worker;
    sample.begin = begin;
    sample.count = count;
    sample.posted = sample.retired = sample.peak = 0;
    sample.filled = sample.drain = 0;
    Queue queues[8];
    __ubuf__ uint32_t buffers[window * batch * 16U];
    for (uint32_t i = 0; i < count; ++i) {
        __gm__ A5SdmaChannel* c = ws->channels + begin + i;
        if (!c->sqBase || !c->rtsqAddress || c->rtsqLength < 4 || c->streamId > 65535 ||
            c->depth <= window * batch || c->tail >= c->depth || c->head != c->tail ||
            AscendC::AtomicCas<uint32_t>(&c->outstanding, 0U, 1U) != 0U) return 2;
        Queue& q = queues[i];
        q.tail = c->tail;
        q.task = c->taskId;
        q.generation = c->generation;
        q.sent = q.done = 0;
    }

    // First two passes post one batch on EVERY queue before any polling.
    // Thereafter skip a blocked queue, preserving FIFO within each window.
    while (sample.retired < count * batches) {
        for (uint32_t i = 0; i < count; ++i) {
            Queue& q = queues[i];
            if (q.done == batches) continue;
            const uint32_t id = begin + i;
            __gm__ A5SdmaCompletionLine* lines =
                reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratch + id * scratchBytes);
            if (q.sent - q.done == window || q.sent == batches) {
                const uint32_t slot = q.done % window;
                if (A5SdmaReadCompletion(lines + 2U * slot + 1) != q.expected[slot]) {
                    if (AscendC::GetSystemCycle() - q.since[slot] >=
                        TILEXR_SDMA_A5_WAIT_TIMEOUT_CYCLES) return 4;
                    continue;
                }
                dsb(DSB_DDR);
                ++q.done;
                ++sample.retired;
                if (q.done == batches && !sample.drain) sample.drain = AscendC::GetSystemCycle();
            }
            if (q.sent == batches) continue;
            const uint32_t requestBase = id * perChannel;
            if (!Post(q, ws->channels + id, lines, requests + requestBase, buffers)) return 3;
            ++sample.posted;
            const uint32_t pending = sample.posted - sample.retired;
            if (pending > sample.peak) sample.peak = pending;
            if (sample.posted == count * window) sample.filled = AscendC::GetSystemCycle();
        }
    }
    for (uint32_t i = 0; i < count; ++i) {
        __gm__ A5SdmaChannel* c = ws->channels + begin + i;
        Queue& q = queues[i];
        c->generation = q.generation;
        c->taskId = q.task;
        c->head = q.tail;
        c->tail = q.tail;
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(c));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(c) + 64U);
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        if (AscendC::AtomicCas<uint32_t>(&c->outstanding, 1U, 0U) != 1U) return 5;
    }
    return 0;
}
} // namespace rr32
