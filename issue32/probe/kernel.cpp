// Copyright (c) 2026 TileXR Project.
// Standalone TU. Reuse the independently launched rr32_warm entry.
#include "kernel_operator.h"
#include <tilexr/comm/args.h>
#include <tilexr/comm/sdma/device/batch.h>
#include "contract.h"

namespace issue32 {
using namespace TileXR::detail;
using TileXR::SDMABatchCopy;
struct State {
    uint32_t tail, task, gen, expected[window];
};

__aicore__ inline uint64_t Now()
{
    __asm__ __volatile__("" ::: "memory");
    const uint64_t t = AscendC::GetSystemCycle();
    __asm__ __volatile__("" ::: "memory");
    return t;
}

// For a one-SQE post, send its completion separately after the timed wave.
// Larger batches include a final marker in the advertised SQE count.
template<bool Trace>
__aicore__ inline bool Post(State& q, __gm__ A5SdmaChannel* ch,
                            __gm__ A5SdmaCompletionLine* marker,
                            __gm__ const SDMABatchCopy* req, uint32_t n,
                            bool withMarker, bool full, const Config& c,
                            __ubuf__ uint32_t* ub, Result& r)
{
    const uint64_t t0 = Trace ? Now() : 0;
    const uint32_t stream = ch->streamId;
    for (uint32_t k = 0; k < n; ++k) {
        __gm__ const SDMABatchCopy* data = req + k;
        const uint64_t src = data->src, dst = data->dst;
        const uint32_t length = data->bytes;
        if (data->reserved || !src || !dst || length != c.size ||
            src > UINT64_MAX - length || dst > UINT64_MAX - length) return false;
        BatchBuild(ub + k * 16U, stream, q.task + k, src, dst, length);
    }
    if (withMarker) {
        q.gen = A5SdmaNextGeneration(q.gen);
        marker->generation = q.gen;
        marker[1].generation = 0;
        BatchBuild(ub + n * 16U, stream, q.task + n, reinterpret_cast<uint64_t>(marker),
                   reinterpret_cast<uint64_t>(marker + 1), TILEXR_SDMA_A5_COMPLETION_BYTES);
    }
    const uint32_t len = n + (withMarker ? 1U : 0U);
    const uint32_t room = ch->depth - q.tail;
    const uint32_t first = len < room ? len : room;
    const uint32_t tail = len < room ? q.tail + len : len - room;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    __gm__ uint32_t* bell = reinterpret_cast<__gm__ uint32_t*>(ch->rtsqAddress);
    const uint64_t t1 = Trace ? Now() : 0;
    if (withMarker) {
        pipe_barrier(PIPE_ALL);
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(marker));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(marker + 1));
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
    }
    const uint64_t t2 = Trace ? Now() : 0;
    // Match BatchPublish, with the trailing DSB charged to barriers.
    set_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    wait_flag(PIPE_S, PIPE_MTE3, static_cast<event_t>(0));
    copy_ubuf_to_gm_align_v2(sq + q.tail * 16ULL, ub, 0, 1, first * 64U, 0, 0, 0);
    if (len > first)
        copy_ubuf_to_gm_align_v2(sq, ub + first * 16U, 0, 1, (len - first) * 64U, 0, 0, 0);
    set_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    wait_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    const uint64_t t3 = Trace ? Now() : 0;
    dsb(DSB_DDR);
    __ubuf__ uint32_t value[8];
    value[0] = tail;
    pipe_barrier(PIPE_ALL);
    const uint64_t t4 = Trace ? Now() : 0;
    copy_ubuf_to_gm_align_v2(bell, value, 0, 1, sizeof(uint32_t), 0, 0, 0);
    set_flag(PIPE_MTE3, PIPE_MTE2, static_cast<event_t>(0));
    wait_flag(PIPE_MTE3, PIPE_MTE2, static_cast<event_t>(0));
    const uint64_t t5 = Trace ? Now() : 0;
    q.tail = tail;
    q.task = (q.task + len) & 65535U;
    if (Trace) {
        r.build += t1 - t0;
        r.sqWrite += t3 - t2;
        r.barriers += (t2 - t1) + (t4 - t3);
        const uint64_t db = t5 - t4;
        r.doorbell += db;
        if (!r.firstBuildStart) {
            r.firstBuildStart = t0;
            r.firstBell = r.minBell = db;
        }
        if (db < r.minBell) r.minBell = db;
        if (db > r.maxBell) r.maxBell = db;
        r.lastBellEnd = t5;
        if (full) r.fullSubmit += t5 - t0;
    }
    return true;
}

template<bool Trace>
__aicore__ inline uint32_t Run(__gm__ A5SdmaWorkspace* ws, __gm__ uint8_t* scratch,
                               __gm__ const SDMABatchCopy* req, const Config& c, Result& r)
{
    if (!A5SdmaWorkspaceValid(ws) || !req || !scratch ||
        (reinterpret_cast<uint64_t>(scratch) & 63U)) return 1;
    const uint32_t width = channels / c.workers, base = r.worker * width;
    const uint32_t cap = Capacity(c.sqes), rounds = Rounds(c);
    __gm__ A5SdmaCompletionLine* lines = reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratch);
    State states[channels];
    __ubuf__ uint32_t buffers[window * limit * 16U];
    for (uint32_t i = 0; i < width; ++i) {
        __gm__ A5SdmaChannel* ch = ws->channels + base + i;
        if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4 || ch->streamId > 65535 ||
            ch->depth <= window * limit || ch->tail >= ch->depth || ch->head != ch->tail ||
            AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) return 2;
        states[i].tail = ch->tail;
        states[i].task = ch->taskId;
        states[i].gen = ch->generation;
    }

    // Keep issue and poll in disjoint intervals. Rotate across all channels
    // before a second post. Retire the oldest wave before reusing its slots.
    uint32_t sent = 0, done = 0;
    while (done < rounds) {
        if (sent == rounds || sent - done == window) {
            const uint32_t slot = done % window;
            const uint64_t poll = Now();
            for (uint32_t i = 0; i < width; ++i) {
                if (!BatchWait(lines + (base + i) * 4 + 2 * slot + 1, states[i].expected[slot]))
                    return 4;
            }
            const uint64_t stop = Now();
            r.wait += stop - poll;
            r.end = stop;
            ++done;
            r.retired += width;
            continue;
        }
        const uint32_t slot = sent % window;
        const uint32_t left = c.count - sent * cap;
        const uint32_t n = left < cap ? left : cap;
        __ubuf__ uint32_t* ub = buffers + slot * limit * 16U;
        const uint64_t begin = Now();
        for (uint32_t i = 0; i < width; ++i) {
            const uint32_t id = base + i;
            if (!Post<Trace>(states[i], ws->channels + id, lines + id * 4 + 2 * slot,
                             req + id * c.count + sent * cap, n, c.sqes != 1,
                             n == cap, c, ub, r)) return 3;
        }
        const uint64_t end = Now();
        if (!sent) {
            r.start = begin;
            r.firstEnd = end;
        }
        r.lastIssue = end;
        r.issueSpans += end - begin;
        if (c.sqes == 1) {
            // Extra control wave is charged only to markerSpans and e2e.
            const uint64_t control = Now();
            for (uint32_t i = 0; i < width; ++i) {
                const uint32_t id = base + i;
                if (!Post<false>(states[i], ws->channels + id, lines + id * 4 + 2 * slot,
                                 req, 0, true, false, c, ub, r)) return 3;
            }
            r.markerSpans += Now() - control;
        }
        for (uint32_t i = 0; i < width; ++i) states[i].expected[slot] = states[i].gen;
        ++sent;
        r.posted += width;
        if (r.posted - r.retired > r.peak) r.peak = r.posted - r.retired;
        r.payloads += n * width;
        r.measuredSqes += (n + (c.sqes != 1)) * width;
        if (n == cap) {
            r.fullSpans += end - begin;
            r.fullPosts += width;
            r.fullMeasured += width * c.sqes;
        }
    }
    for (uint32_t i = 0; i < width; ++i) {
        __gm__ A5SdmaChannel* ch = ws->channels + base + i;
        ch->head = states[i].tail;
        ch->tail = states[i].tail;
        ch->taskId = states[i].task;
        ch->generation = states[i].gen;
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch));
        A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(ch) + 64U);
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        if (AscendC::AtomicCas<uint32_t>(&ch->outstanding, 1U, 0U) != 1U) return 5;
    }
    return 0;
}
// Keep diagnostics outside all measured intervals. A nonzero transport
// failure always takes precedence over an incomplete timing record.
__aicore__ inline uint32_t TimingStatus(const Result& r)
{
    if (r.status) return static_cast<uint32_t>(r.status);
    if (!r.start || r.firstEnd <= r.start || r.lastIssue < r.firstEnd || r.end <= r.lastIssue)
        return 6;
    if (!r.issueSpans || !r.fullSpans || !r.wait || r.fullSpans > r.issueSpans ||
        (r.sqes == 1) != (r.markerSpans != 0) ||
        r.issueSpans + r.wait + r.markerSpans > r.end - r.start) return 7;
    return 0;
}

// Only after the GM line has been cleaned. Read it via MTE2 rather than
// reloading the same scalar cache. Compare each 64-bit field by value.
__aicore__ inline bool TimingLineMatches(GM_ADDR line, const Result& r)
{
    __ubuf__ uint32_t words[16];
    copy_gm_to_ubuf_align_v2(words, reinterpret_cast<__gm__ uint32_t*>(line),
                             0, 1, 64U, 0, 0, false, 0, 0, 0);
    set_flag(PIPE_MTE2, PIPE_S, static_cast<event_t>(0));
    wait_flag(PIPE_MTE2, PIPE_S, static_cast<event_t>(0));
    const uint64_t expected[8] = {r.start, r.firstEnd, r.lastIssue, r.end,
                                  r.issueSpans, r.wait, r.markerSpans, r.fullSpans};
    for (uint32_t i = 0; i < 8; ++i) {
        const uint64_t observed = static_cast<uint64_t>(words[2 * i]) |
            (static_cast<uint64_t>(words[2 * i + 1]) << 32U);
        if (observed != expected[i]) return false;
    }
    return true;
}

__aicore__ inline void Save(GM_ADDR output, uint32_t id, const Result& r)
{
    static_assert(offsetof(Result, build) == 64 && offsetof(Result, status) == 136,
                  "issue32 cache line layout");
    GM_ADDR line = output + id * sizeof(Result);
    __gm__ volatile Result* out = reinterpret_cast<__gm__ volatile Result*>(line);
    uint32_t status = TimingStatus(r);
    // A Result is not a uint64_t array. Publish named members as in rr32.
    out->start = r.start;
    out->firstEnd = r.firstEnd;
    out->lastIssue = r.lastIssue;
    out->end = r.end;
    out->issueSpans = r.issueSpans;
    out->wait = r.wait;
    out->markerSpans = r.markerSpans;
    out->fullSpans = r.fullSpans;
    pipe_barrier(PIPE_ALL);
    A5SdmaCleanCacheLine(line);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    if (!status && !TimingLineMatches(line, r)) status = 8;

    out->build = r.build;
    out->sqWrite = r.sqWrite;
    out->barriers = r.barriers;
    out->doorbell = r.doorbell;
    out->firstBell = r.firstBell;
    out->minBell = r.minBell;
    out->maxBell = r.maxBell;
    out->fullSubmit = r.fullSubmit;
    out->worker = r.worker;
    out->posted = r.posted;
    out->retired = r.retired;
    out->payloads = r.payloads;
    out->measuredSqes = r.measuredSqes;
    out->fullPosts = r.fullPosts;
    out->peak = r.peak;
    out->mainWorkers = r.mainWorkers;
    out->size = r.size;
    out->sqes = r.sqes;
    out->count = r.count;
    out->diag = r.diag;
    out->fullMeasured = r.fullMeasured;
    out->firstBuildStart = r.firstBuildStart;
    out->lastBellEnd = r.lastBellEnd;
    out->status = status;
    pipe_barrier(PIPE_ALL);
    A5SdmaCleanCacheLine(line + 64U);
    A5SdmaCleanCacheLine(line + 128U);
    A5SdmaCleanCacheLine(line + 192U);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}
} // namespace issue32

extern "C" __global__ __aicore__ void issue32_main(GM_ADDR workspace, GM_ADDR scratch,
    GM_ADDR requests, GM_ADDR output, uint32_t workers, uint32_t size, uint32_t sqes,
    uint32_t count, uint32_t diag)
{
    const uint32_t id = AscendC::GetBlockIdx();
    issue32::Config c{workers, size, sqes, count, diag};
    if (!output || id >= issue32::channels) return;
    issue32::Result r{};
    r.worker = id;
    r.mainWorkers = workers;
    r.size = size;
    r.sqes = sqes;
    r.count = count;
    r.diag = diag;
    __gm__ TileXR::detail::A5SdmaWorkspace* ws = reinterpret_cast<__gm__ TileXR::detail::A5SdmaWorkspace*>(workspace);
    __gm__ const TileXR::SDMABatchCopy* list = reinterpret_cast<__gm__ const TileXR::SDMABatchCopy*>(requests);
    r.status = 1;
    if (issue32::Valid(c) && id < workers) {
        r.status = diag ? issue32::Run<true>(ws, scratch, list, c, r)
                        : issue32::Run<false>(ws, scratch, list, c, r);
    }
    issue32::Save(output, id, r);
}
