// Copyright (c) 2026 TileXR Project.
// Standalone TU. Launch ablation_warm separately and synchronize first.
#include "kernel_operator.h"
#include <tilexr/comm/args.h>
#include <tilexr/comm/sdma/device/batch.h>
#include "ablation.h"

namespace issue32 {
using namespace TileXR::detail;
using TileXR::SDMABatchCopy;
constexpr uint32_t maxWidth = channels / 8U;
constexpr uint32_t bufferWords = maxWidth * window * limit * 16U;
static_assert(bufferWords * sizeof(uint32_t) == 65536U, "four independent double buffers");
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

// Exclusive fresh workspace. Only A3 and M2 need this separate, synchronized launch.
__aicore__ inline bool Good(__gm__ const SDMABatchCopy* p)
{
    return p->bytes == 512 && !p->reserved && p->src && p->dst &&
           p->src <= UINT64_MAX - 512 && p->dst <= UINT64_MAX - 512;
}

__aicore__ inline bool Ready(__gm__ A5SdmaChannel* ch, GM_ADDR scratch,
                             __gm__ const SDMABatchCopy* req, uint32_t id, uint32_t mode)
{
    __gm__ volatile Ticket* t = reinterpret_cast<__gm__ volatile Ticket*>(scratch + scratchBytes) + id;
    return t->ready == 1 && t->mode == mode && t->id == id &&
        t->sq == ch->sqBase && t->scratch == reinterpret_cast<uint64_t>(scratch) &&
        t->requests == reinterpret_cast<uint64_t>(req) && t->bell == ch->rtsqAddress &&
        t->stream == ch->streamId && t->task == ch->taskId && t->tail == ch->tail &&
        t->generation == ch->generation && t->depth == ch->depth;
}

__aicore__ inline void Prepare(GM_ADDR workspace, GM_ADDR scratch, GM_ADDR requests,
                               uint32_t mode, uint32_t id)
{
    __gm__ A5SdmaWorkspace* ws = reinterpret_cast<__gm__ A5SdmaWorkspace*>(workspace);
    if ((mode != A3 && mode != M2) || !ws || !scratch || !requests || id >= channels ||
        (reinterpret_cast<uint64_t>(scratch) & 63U) || !A5SdmaWorkspaceValid(ws)) return;
    __gm__ A5SdmaChannel* ch = ws->channels + id;
    if (!ch->sqBase || (ch->sqBase & 63U) || !ch->rtsqAddress || ch->rtsqLength < 4 ||
        ch->streamId > 65535 || ch->depth <= window * limit || ch->tail >= ch->depth ||
        ch->head != ch->tail || ch->outstanding) return;
    __gm__ volatile Ticket* t = reinterpret_cast<__gm__ volatile Ticket*>(scratch + scratchBytes) + id;
    if (t->ready) return;
    const uint32_t count = mode == A3 ? 1 : 1600;
    __gm__ const SDMABatchCopy* list = reinterpret_cast<__gm__ const SDMABatchCopy*>(requests) + id * count;
    for (uint32_t i = 0; i < count; ++i) if (!Good(list + i)) return;
    if (AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) return;
    __gm__ A5SdmaSqe* dst = mode == A3 ?
        reinterpret_cast<__gm__ A5SdmaSqe*>(ch->sqBase) + ch->tail :
        reinterpret_cast<__gm__ A5SdmaSqe*>(scratch + imageOffset) + id * imageEntries;
    uint32_t entry = 0;
    for (uint32_t i = 0; i < count; ++i) {
        A5SdmaBuildSqe(dst + entry, ch->streamId, ch->taskId + entry,
                       list[i].src, list[i].dst, 512);
        ++entry;
        if (mode == M2 && ((i + 1) % 127 == 0 || i + 1 == count)) {
            const uint64_t src = reinterpret_cast<uint64_t>(scratch) + id * 256U + ((i / 127) % 2) * 128U;
            A5SdmaBuildSqe(dst + entry, ch->streamId, ch->taskId + entry, src, src + 64, 64);
            ++entry;
        }
    }
    pipe_barrier(PIPE_ALL);
    for (uint32_t i = 0; i < entry; ++i)
        A5SdmaCleanCacheLine(reinterpret_cast<GM_ADDR>(dst + i));
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    if (AscendC::AtomicCas<uint32_t>(&ch->outstanding, 1U, 0U) != 1U ||
        entry != (mode == A3 ? 1U : imageEntries)) return;
    t->sq = ch->sqBase;
    t->scratch = reinterpret_cast<uint64_t>(scratch);
    t->requests = reinterpret_cast<uint64_t>(requests);
    t->bell = ch->rtsqAddress;
    t->stream = ch->streamId;
    t->task = ch->taskId;
    t->tail = ch->tail;
    t->generation = ch->generation;
    t->depth = ch->depth;
    t->id = id;
    t->mode = mode;
    t->ready = 1;
    pipe_barrier(PIPE_ALL);
    A5SdmaCleanCacheLine(scratch + scratchBytes + id * 64);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}

__aicore__ inline void Patch(__ubuf__ uint32_t* p, uint32_t task, uint64_t src, uint64_t dst)
{
    __ubuf__ A5SdmaSqe* s = reinterpret_cast<__ubuf__ A5SdmaSqe*>(p);
    s->taskId = static_cast<uint16_t>(task);
    s->srcAddressLow = static_cast<uint32_t>(src);
    s->srcAddressHigh = static_cast<uint32_t>(src >> 32);
    s->dstAddressLow = static_cast<uint32_t>(dst);
    s->dstAddressHigh = static_cast<uint32_t>(dst >> 32);
}

// For a one-SQE post, send its completion separately after the timed wave.
// Larger batches include a final marker in the advertised SQE count.
template<bool Trace, Mode M>
__aicore__ inline bool Post(State& q, __gm__ A5SdmaChannel* ch,
                            __gm__ A5SdmaCompletionLine* marker,
                            __gm__ const SDMABatchCopy* req, uint32_t n,
                            bool withMarker, bool full, const Config& c,
                            __ubuf__ uint32_t* ub, Result& r, GM_ADDR image)
{
    const uint64_t t0 = Trace ? Now() : 0;
    const uint32_t stream = ch->streamId;
    for (uint32_t k = 0; M != M2 && k < n; ++k) {
        __gm__ const SDMABatchCopy* data = req + k;
        const uint64_t src = data->src, dst = data->dst;
        const uint32_t length = data->bytes;
        if (data->reserved || !src || !dst || length != c.size ||
            src > UINT64_MAX - length || dst > UINT64_MAX - length) return false;
        if (M == A1 || M == M1) Patch(ub + k * 16U, q.task + k, src, dst);
        else BatchBuild(ub + k * 16U, stream, q.task + k, src, dst, length);
    }
    if (withMarker) {
        q.gen = A5SdmaNextGeneration(q.gen);
        marker->generation = q.gen;
        marker[1].generation = 0;
        if (M != M2) BatchBuild(ub + n * 16U, stream, q.task + n, reinterpret_cast<uint64_t>(marker),
                   reinterpret_cast<uint64_t>(marker + 1), TILEXR_SDMA_A5_COMPLETION_BYTES);
    }
    const uint32_t len = n + (withMarker ? 1U : 0U);
    const uint32_t room = ch->depth - q.tail;
    const uint32_t first = len < room ? len : room;
    const uint32_t tail = len < room ? q.tail + len : len - room;
    __gm__ uint32_t* sq = reinterpret_cast<__gm__ uint32_t*>(ch->sqBase);
    __gm__ uint32_t* bell = reinterpret_cast<__gm__ uint32_t*>(ch->rtsqAddress);
    __ubuf__ uint32_t value[8];
    // A2 stages the value before the existing S -> MTE3 dependency.
    if (M == A2) value[0] = tail;
    if (M == M2) {
        copy_gm_to_ubuf_align_v2(ub, reinterpret_cast<__gm__ uint32_t*>(image),
                                 0, 1, len * 64U, 0, 0, false, 0, 0, 0);
        set_flag(PIPE_MTE2, PIPE_S, static_cast<event_t>(0));
        wait_flag(PIPE_MTE2, PIPE_S, static_cast<event_t>(0));
    }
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
    copy_ubuf_to_gm_align_v2(sq + q.tail * 16ULL, ub, 0, 1, M == A2 ? 64U : first * 64U, 0, 0, 0);
    if (M != A2 && len > first)
        copy_ubuf_to_gm_align_v2(sq, ub + first * 16U, 0, 1, (len - first) * 64U, 0, 0, 0);
    set_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    wait_flag(PIPE_MTE3, PIPE_S, static_cast<event_t>(0));
    const uint64_t t3 = Trace ? Now() : 0;
    dsb(DSB_DDR);
    if (M != A2) value[0] = tail;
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

template<bool Trace, Mode M>
__aicore__ inline uint32_t Run(__gm__ A5SdmaWorkspace* ws, __gm__ uint8_t* scratch,
                               __gm__ const SDMABatchCopy* req, const Config& c, Result& r,
                               __ubuf__ uint32_t* buffers)
{
    if (!A5SdmaWorkspaceValid(ws) || !req || !scratch ||
        (reinterpret_cast<uint64_t>(scratch) & 63U)) return 1;
    const uint32_t width = channels / c.workers, base = r.worker * width;
    const uint32_t cap = Capacity(c.sqes), rounds = Rounds(c);
    __gm__ A5SdmaCompletionLine* lines = reinterpret_cast<__gm__ A5SdmaCompletionLine*>(scratch);
    if (width > maxWidth) return 1;
    State states[channels];
    __ubuf__ uint32_t staged[8];
    __gm__ uint32_t* stagedBell = nullptr;
    for (uint32_t i = 0; i < width; ++i) {
        __gm__ A5SdmaChannel* ch = ws->channels + base + i;
        if (!ch->sqBase || !ch->rtsqAddress || ch->rtsqLength < 4 || ch->streamId > 65535 ||
            ch->depth <= window * limit || ch->tail >= ch->depth || ch->head != ch->tail ||
            AscendC::AtomicCas<uint32_t>(&ch->outstanding, 0U, 1U) != 0U) return 2;
        if ((M == M2 || M == A3) && !Ready(ch, scratch, req, base + i, M)) return 9;
        if (M == A1 || M == M1) {
            for (uint32_t slot = 0; slot < (M == M1 ? window : 1U); ++slot)
                for (uint32_t k = 0; k < cap; ++k)
                    BatchBuild(buffers + ((i * window + slot) * limit + k) * 16U,
                               ch->streamId, 0, 0, 0, 512);
        }
        if (M == A3) {
            stagedBell = reinterpret_cast<__gm__ uint32_t*>(ch->rtsqAddress);
            staged[0] = ch->tail + 1 == ch->depth ? 0 : ch->tail + 1;
            pipe_barrier(PIPE_ALL);
            dsb(DSB_DDR);
        }
        states[i].tail = ch->tail;
        states[i].task = ch->taskId;
        states[i].gen = ch->generation;
    }

    if (M == A1 || M == M1) pipe_barrier(PIPE_ALL);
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
        uint64_t end;
        if (M == A3) {
            // One queue per worker. All 32 SQ writes completed in the prior launch.
            const uint64_t a = Trace ? Now() : 0;
            copy_ubuf_to_gm_align_v2(stagedBell, staged, 0, 1, 4U, 0, 0, 0);
            set_flag(PIPE_MTE3, PIPE_MTE2, static_cast<event_t>(0));
            wait_flag(PIPE_MTE3, PIPE_MTE2, static_cast<event_t>(0));
            const uint64_t b = Trace ? Now() : 0;
            end = Now();
            if (Trace) {
                r.firstBuildStart = a;
                r.lastBellEnd = b;
                r.doorbell = r.minBell = r.maxBell = r.firstBell = r.fullSubmit = b - a;
            }
            states[0].tail = staged[0];
            states[0].task = (states[0].task + 1U) & 65535U;
        } else {
            for (uint32_t i = 0; i < width; ++i) {
                const uint32_t id = base + i;
                GM_ADDR image = M == M2 ? scratch + imageOffset +
                    (id * imageEntries + sent * limit) * 64U : nullptr;
                if (!Post<Trace, M>(states[i], ws->channels + id, lines + id * 4 + 2 * slot,
                                    req + id * c.count + sent * cap, n, c.sqes != 1, n == cap, c,
                                    ub + (M == M1 ? i * window * limit * 16U : 0U), r, image)) return 3;
            }
            end = Now();
        }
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
                if (!Post<false, B0>(states[i], ws->channels + id, lines + id * 4 + 2 * slot,
                                 req, 0, true, false, c, ub, r, nullptr)) return 3;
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

extern "C" __global__ __aicore__ void ablation_prepare(GM_ADDR workspace, GM_ADDR scratch,
    GM_ADDR requests, uint32_t mode)
{
    issue32::Prepare(workspace, scratch, requests, mode, AscendC::GetBlockIdx());
}

extern "C" __global__ __aicore__ void ablation_main(GM_ADDR workspace, GM_ADDR scratch,
    GM_ADDR requests, GM_ADDR output, uint32_t workers, uint32_t size, uint32_t sqes,
    uint32_t count, uint32_t diag, uint32_t mode)
{
    const uint32_t id = AscendC::GetBlockIdx();
    issue32::Config c{workers, size, sqes, count, diag};
    if (!output || id >= issue32::channels) return;
    // One private allocation per AIV, outside all mutually exclusive specializations.
    // M1 uses up to four channel pairs. Other modes use only the first pair.
    __ubuf__ uint32_t buffers[issue32::bufferWords];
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
    if (workspace && issue32::Allowed(c, mode) && id < workers) {
        switch (mode) {
        case issue32::B0:
            r.status = diag ? issue32::Run<true, issue32::B0>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::B0>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::A1:
            r.status = diag ? issue32::Run<true, issue32::A1>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::A1>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::A2:
            r.status = diag ? issue32::Run<true, issue32::A2>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::A2>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::A3:
            r.status = diag ? issue32::Run<true, issue32::A3>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::A3>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::B0_batch:
            r.status = diag ? issue32::Run<true, issue32::B0_batch>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::B0_batch>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::M1:
            r.status = diag ? issue32::Run<true, issue32::M1>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::M1>(ws, scratch, list, c, r, buffers);
            break;
        case issue32::M2:
            r.status = diag ? issue32::Run<true, issue32::M2>(ws, scratch, list, c, r, buffers)
                            : issue32::Run<false, issue32::M2>(ws, scratch, list, c, r, buffers);
            break;
        }
    }
    issue32::Save(output, id, r);
}
