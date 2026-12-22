// Copyright (c) 2026 TileXR Project.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <deque>
#include <vector>
#include "validate.h"
#define GetSystemCycle StubClock
#include "kernel_operator.h"
#undef GetSystemCycle

static uint32_t block;
static bool stalled;
namespace AscendC {
inline uint64_t GetSystemCycle()
{
    static uint64_t t = 1;
    return t += stalled ? 1000000000ULL : 1;
}
inline uint32_t GetBlockIdx() { return block; }
enum class TPosition { VECCALC };
template<TPosition> struct TBuf {
    uint8_t data[64];
    template<class T> LocalTensor<T> Get() { return {data}; }
};
struct TPipe {
    template<class B> void InitBuffer(B& b, unsigned n) { assert(n == sizeof(b.data)); }
};
}
#define __CCE__ 1
#define __CCE_IS_AICORE__ 1
#define TILEXR_SDMA_FORCE_A5 1
#define __global__
#include "kernel.cpp"

using namespace issue32;
using namespace TileXR::detail;
using TileXR::SDMABatchCopy;
constexpr unsigned depth = 2049;
static Workspace ws;
static A5SdmaSqe ring[channels][depth];
alignas(64) static uint8_t scratch[channels][256];
static uint32_t db[channels], head[channels], copied[channels], retired[channels];
static std::deque<uint32_t> pending[channels];
static std::vector<SDMABatchCopy> req;
static unsigned first, width, bells;
static Config cfg;
static Result* damageOnRead;

void Publish(uint32_t* dst, const uint32_t* src, uint32_t len)
{
    for (unsigned i = first; i < first + width; ++i) {
        if (dst != db + i) continue;
        assert(len == 4 && *src < depth && i == first + bells % width);
        assert(pending[i].size() < (cfg.sqes == 1 ? 4U : 2U));
        pending[i].push_back(*src);
        ++bells;
        return;
    }
    const auto diff = uintptr_t(dst) - uintptr_t(ring);
    assert(diff < sizeof(ring) && diff % sizeof(ring[0]) + len <= sizeof(ring[0]));
    std::memcpy(dst, src, len);
}

// On each poll consume one marker per active queue. A one-data-SQE
// doorbell must have a separate marker doorbell after the whole wave.
void Progress()
{
    if (damageOnRead) {
        // Corrupt only the upper half between the GM store and MTE2 read.
        damageOnRead->lastIssue ^= uint64_t{1} << 40;
        damageOnRead = nullptr;
        return;
    }
    if (stalled) return;
    for (unsigned i = first; i < first + width; ++i) {
        if (pending[i].empty()) continue;
        const auto n = std::min(Capacity(cfg.sqes), cfg.count - copied[i]);
        for (unsigned k = 0; k <= n; ++k) {
            const auto& actual = ring[i][head[i]];
            assert((actual.transferFlags & (3U << 12)) == 0);
            const auto task = (65530 + copied[i] + retired[i]) & 65535;
            uint64_t src, dst;
            uint32_t len;
            if (k == n) {
                src = uintptr_t(scratch[i] + 128 * (retired[i] % 2));
                dst = src + 64;
                len = 64;
                ++retired[i];
                assert(*reinterpret_cast<uint32_t*>(src) == retired[i]);
                std::memcpy(reinterpret_cast<void*>(dst), reinterpret_cast<void*>(src), len);
            } else {
                const auto& r = req.at(i * cfg.count + copied[i]++);
                src = r.src;
                dst = r.dst;
                len = cfg.size;
            }
            A5SdmaSqe ref;
            A5SdmaBuildSqe(&ref, i, task, src, dst, len);
            assert(!std::memcmp(&ref, &actual, sizeof(ref)));
            head[i] = (head[i] + 1) % depth;
            if (cfg.sqes == 1 || k == n) {
                assert(!pending[i].empty() && head[i] == pending[i].front());
                pending[i].pop_front();
            }
        }
    }
}

static void CheckPublication()
{
    Result rows[channels];
    std::memset(rows, 0xff, sizeof(rows));
    auto* out = reinterpret_cast<uint8_t*>(rows);
    Result r{};
    r.start = 618332227842277ULL;
    r.posted = r.retired = r.payloads = r.measuredSqes = r.fullPosts = r.peak = r.fullMeasured = 32;
    r.mainWorkers = r.sqes = r.count = 1;
    r.size = 512;
    // Reconstruct the failed S1 signature. Reject it without filling in times.
    Save(out, 0, r);
    assert(rows[0].status == 6 && rows[0].start == r.start && !rows[0].firstEnd);
    r.firstEnd = r.lastIssue = r.start + 1937;
    r.end = r.start + 5803;
    Save(out, 0, r);
    assert(rows[0].status == 7);
    r.issueSpans = r.fullSpans = 1937;
    r.wait = 428;
    r.markerSpans = 2777;
    Save(out, 0, r);
    assert(std::memcmp(&rows[0], &r, sizeof(r)) == 0);
    for (unsigned i = 1; i < channels; ++i) {
        const auto* p = reinterpret_cast<const unsigned char*>(&rows[i]);
        for (size_t j = 0; j < sizeof(r); ++j) assert(p[j] == 0xff);
    }
    damageOnRead = rows;
    Save(out, 0, r);
    assert(!damageOnRead && rows[0].status == 8 && rows[0].lastIssue != r.lastIssue);
    r.status = 4;
    r.start = 0;
    Save(out, 0, r);
    assert(rows[0].status == 4);
}

static void Exercise(Config c)
{
    cfg = c;
    ws = {};
    ws.header = {TILEXR_SDMA_A5_WORKSPACE_MAGIC, TILEXR_SDMA_A5_ABI_VERSION,
                 TILEXR_SDMA_A5_BACKEND_KIND, TILEXR_SDMA_A5_CHANNEL_COUNT, 64,
                 sizeof(A5SdmaChannel), sizeof(ws), UINT32_MAX, {}};
    std::memset(scratch, 0, sizeof(scratch));
    for (unsigned i = 0; i < channels; ++i) {
        auto& ch = ws.channels[i];
        ch.sqBase = uintptr_t(ring[i]);
        ch.rtsqAddress = uintptr_t(db + i);
        ch.depth = depth;
        ch.rtsqLength = 4;
        ch.streamId = i;
        ch.taskId = 65530;
        ch.generation = UINT32_MAX;
        copied[i] = retired[i] = 0;
        ch.head = ch.tail = head[i] = depth - 1 - i;
        pending[i].clear();
    }
    req.resize(channels * c.count);
    for (unsigned i = 0; i < req.size(); ++i)
        req[i] = {0x800000000ULL + (req.size() - 1 - i) * stride, 0x100000000ULL + i * stride, c.size, 0};
    const auto before = ws;
    Result rows[channels];
    std::memset(rows, 0xff, sizeof(rows));
    width = channels / c.workers;
    for (block = 0; block < c.workers; ++block) {
        first = block * width;
        bells = 0;
        issue32_main(reinterpret_cast<uint8_t*>(&ws), scratch[0], reinterpret_cast<uint8_t*>(req.data()),
                     reinterpret_cast<uint8_t*>(rows), c.workers, c.size, c.sqes, c.count, c.diag);
        if (stalled) {
            assert(rows[block].status == 4 && ws.channels[first].outstanding);
            return;
        }
        assert(bells == width * Rounds(c) * (c.sqes == 1 ? 2U : 1U));
        assert(rows[block].status == 0);
    }
    for (unsigned i = 0; i < channels; ++i)
        assert(copied[i] == c.count && retired[i] == Rounds(c) && pending[i].empty());
    Summary s{};
    assert(Check(c, rows, before, ws, s));
    if (c.workers == 1 && c.count == 1 && c.size == 512 && c.diag == 0) {
        const auto valid = rows[0];
        rows[0].start = 618332227842277ULL;
        rows[0].firstEnd = rows[0].lastIssue = rows[0].end = 0;
        rows[0].issueSpans = rows[0].wait = rows[0].markerSpans = rows[0].fullSpans = 0;
        assert(rows[0].status == 0 && !Check(c, rows, before, ws, s));
        rows[0] = valid;
        assert(Check(c, rows, before, ws, s));
    }
    assert(s.posts == channels * Rounds(c) && s.data == req.size());
    assert(s.sqes == req.size() + (c.sqes == 1 ? 0 : s.posts));
    for (uint32_t i = 0; i < c.workers; ++i) {
        const auto& r = rows[i];
        // The stub clock advances once per read. Detect misplaced segments,
        // a control doorbell counted as data or a poll inside the issue span.
        const uint64_t events = c.diag * r.posted;
        assert(r.build == events && r.sqWrite == events);
        assert(r.barriers == 2 * events && r.doorbell == events);
        assert(r.fullSubmit == 5 * c.diag * r.fullPosts);
        assert(r.issueSpans == 6 * events + Rounds(c));
        assert(r.markerSpans == (c.sqes == 1 ? Rounds(c) : 0));
        assert(r.wait == (width + 1) * Rounds(c));
        assert(r.end > r.lastIssue && r.end - r.start >= r.wait + r.issueSpans + r.markerSpans);
    }
    assert(s.submitTotal == c.diag * s.posts * 5);
    assert(s.firstWave == rows[c.workers - 1].firstEnd - rows[0].start);
    // For the offline parser test only. These synthetic clock samples are
    // written under a temporary model directory and never used as timings.
    if (const char* model = std::getenv("ISSUE32_MODEL_DIR")) {
        const std::string prefix = std::string(model) + "/w" + std::to_string(c.workers) +
            "-b" + std::to_string(c.size) + "-s" + std::to_string(c.sqes) +
            "-n" + std::to_string(c.count) + "-d" + std::to_string(c.diag);
        for (const char* suffix : {"-r1.bin", "-r2.bin"}) {
            FILE* f = std::fopen((prefix + suffix).c_str(), "wb");
            assert(f && std::fwrite(rows, sizeof(Result), c.workers, f) == c.workers);
            assert(!std::fclose(f));
        }
    }
    ++rows[0].measuredSqes;
    assert(!Check(c, rows, before, ws, s));
    --rows[0].measuredSqes;
    const auto saved = rows[0];
    rows[0].wait = rows[0].end - rows[0].start;
    assert(!Check(c, rows, before, ws, s));
    rows[0] = saved;
    rows[0].doorbell = rows[0].issueSpans + 1;
    assert(!Check(c, rows, before, ws, s));
    rows[0] = saved;
    rows[0].status = 4;
    assert(!Check(c, rows, before, ws, s));
    rows[0] = saved;
    ++ws.channels[31].tail;
    assert(!Check(c, rows, before, ws, s));
}

int main()
{
    CheckPublication();
    assert(!Valid({2, 512, 128, 1600, 0}) && !Valid({4, 300, 16, 1600, 0}));
    assert(!Valid({4, 512, 0, 0, 0}) && !Valid({4, 512, 128, 1600, 2}));
    for (unsigned diag : {0, 1}) {
        for (unsigned workers : {1, 4, 8, 16, 32})
            for (unsigned size : {512, 1024})
                for (unsigned batch : {1, 16, 32, 64, 128}) {
                    Exercise({workers, size, batch, Capacity(batch), diag});
                    Exercise({workers, size, batch, 1600, diag});
                }
    }
    stalled = true;
    Exercise({1, 512, 1, 1, 1});
    std::puts("issue32 host model passed");
}
