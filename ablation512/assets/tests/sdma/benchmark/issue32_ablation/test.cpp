// Copyright (c) 2026 TileXR Project.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <deque>
#include <vector>
#include "../issue32/validate.h"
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
#include "warm.cpp"
#include "check.h"

using namespace issue32;
using namespace TileXR::detail;
using TileXR::SDMABatchCopy;
constexpr unsigned depth = 2049;
static Workspace ws;
alignas(64) static A5SdmaSqe ring[channels][depth];
alignas(64) static uint8_t arena[arenaBytes];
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
                src = uintptr_t(arena + i * 256 + 128 * (retired[i] % 2));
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

static void Exercise(Config c, Mode mode, bool stale = false)
{
    cfg = c;
    ws = {};
    ws.header = {TILEXR_SDMA_A5_WORKSPACE_MAGIC, TILEXR_SDMA_A5_ABI_VERSION,
                 TILEXR_SDMA_A5_BACKEND_KIND, TILEXR_SDMA_A5_CHANNEL_COUNT, 64,
                 sizeof(A5SdmaChannel), sizeof(ws), UINT32_MAX, {}};
    std::memset(arena, 0, sizeof(arena));
    std::memset(ring, 0xa5, sizeof(ring));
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
    TileXR::CommArgs comm{};
    comm.extraFlag = TileXR::ExtraFlag::SDMA;
    comm.sdmaWorkspacePtr = reinterpret_cast<GM_ADDR>(&ws);
    rr32::Sample warm{};
    block = 0;
    ablation_warm(reinterpret_cast<uint8_t*>(&comm), reinterpret_cast<uint8_t*>(&warm), 1);
    assert(warm.status == 0 && warm.count == 32 && warm.end > warm.start);
    assert(!std::memcmp(&ws, &before, sizeof(ws)));
    Result rows[channels];
    std::memset(rows, 0xff, sizeof(rows));
    auto* list = reinterpret_cast<uint8_t*>(req.data());
    auto* workspace = reinterpret_cast<uint8_t*>(&ws);
    if (mode == A3 || mode == M2) {
        for (block = 0; block < channels; ++block) {
            ablation_prepare(workspace, arena, list, mode);
            assert(Ready(ws.channels + block, arena, req.data(), block, mode));
        }
        assert(!std::memcmp(&ws, &before, sizeof(ws)));
        auto check = [&]() {
            return CheckPrep(c, mode, before, arena, sizeof(arena), uintptr_t(arena),
                             req.data(), req.size(), uintptr_t(list));
        };
        assert(check());
        const size_t bad = mode == A3 ? scratchBytes : arenaBytes - 1;
        arena[bad] ^= 1;
        assert(!check());
        arena[bad] ^= 1;
        assert(check());
        if (stale) ++ws.channels[0].taskId;
    }
    std::vector<uint8_t> frozen(arena + scratchBytes, arena + arenaBytes);
    width = channels / c.workers;
    for (block = 0; block < c.workers; ++block) {
        first = block * width;
        bells = 0;
        ablation_main(workspace, arena, list, reinterpret_cast<uint8_t*>(rows),
                      c.workers, c.size, c.sqes, c.count, c.diag, mode);
        if (stale) {
            assert(rows[block].status == 9 && bells == 0);
            return;
        }
        if (stalled) {
            assert(rows[block].status == 4 && ws.channels[first].outstanding);
            return;
        }
        assert(bells == width * Rounds(c) * (c.sqes == 1 ? 2U : 1U));
        assert(rows[block].status == 0);
    }
    for (unsigned i = 0; i < channels; ++i)
        assert(copied[i] == c.count && retired[i] == Rounds(c) && pending[i].empty());
    assert(!std::memcmp(frozen.data(), arena + scratchBytes, frozen.size()));
    Summary s{};
    assert(Check(c, rows, before, ws, s));
    if (c.workers == 32 && c.count == 1 && c.size == 512 && c.diag == 0) {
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
        const uint64_t normal = mode == A3 ? 0 : events;
        assert(r.build == normal && r.sqWrite == normal);
        assert(r.barriers == 2 * normal && r.doorbell == events);
        assert(r.fullSubmit == (mode == A3 ? 1U : 5U) * c.diag * r.fullPosts);
        assert(r.issueSpans == (mode == A3 ? 2U : 6U) * events + Rounds(c));
        assert(r.markerSpans == (c.sqes == 1 ? Rounds(c) : 0));
        assert(r.wait == (width + 1) * Rounds(c));
        assert(r.end > r.lastIssue && r.end - r.start >= r.wait + r.issueSpans + r.markerSpans);
    }
    assert(s.submitTotal == c.diag * s.posts * (mode == A3 ? 1U : 5U));
    assert(s.firstWave == rows[c.workers - 1].firstEnd - rows[0].start);
    // For the offline parser test only. These synthetic clock samples are
    // written under a temporary model directory and never used as timings.
    if (const char* model = std::getenv("ISSUE32_MODEL_DIR")) {
        const std::string prefix = std::string(model) + "/m" + std::to_string(mode) + "-w" + std::to_string(c.workers) +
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
    assert(!Allowed({8, 512, 1, 1, 0}, A1));
    assert(!Allowed({32, 512, 128, 1600, 0}, A3));
    assert(!Allowed({32, 512, 1, 1, 0}, M1));
    assert(!Allowed({4, 512, 128, 1600, 0}, M2));
    assert(!Allowed({32, 512, 128, 1600, 0}, 7));
    assert(!Allowed({32, 1024, 1, 1, 0}, B0));
    assert(!Allowed({32, 512, 1, 1, 2}, A2));
    for (unsigned diag : {0, 1}) {
        for (Mode mode : {B0, A1, A2, A3}) Exercise({32, 512, 1, 1, diag}, mode);
        for (Mode mode : {B0_batch, M1, M2})
            for (unsigned w : {8, 32}) Exercise({w, 512, 128, 1600, diag}, mode);
    }
    Exercise({32, 512, 1, 1, 0}, A3, true);
    Exercise({8, 512, 128, 1600, 0}, M2, true);
    stalled = true;
    Exercise({32, 512, 1, 1, 1}, A2);
    std::puts("ablation host model passed");
}
