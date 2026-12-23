// Copyright (c) 2026 TileXR Project.
#pragma once
#include <cstdint>

namespace issue32 {
constexpr uint32_t channels = 32, stride = 4096, limit = 128, window = 13;
#ifdef __CCE_IS_AICORE__
#define ISSUE_FN __aicore__ inline
#else
#define ISSUE_FN inline
#endif
struct Config {
    uint32_t workers, size, sqes, count, diag; // count is per channel
};
ISSUE_FN uint32_t Capacity(uint32_t n) { return n == 1 ? 1 : n - 1; }
ISSUE_FN uint32_t Rounds(const Config& c)
{
    const uint32_t cap = Capacity(c.sqes);
    return (c.count + cap - 1) / cap;
}
ISSUE_FN bool Valid(const Config& c)
{
    return (c.workers == 1 || c.workers == 4 || c.workers == 8 ||
            c.workers == 16 || c.workers == 32) && (c.size == 512 || c.size == 1024) &&
           (c.sqes == 1 || c.sqes == 16 || c.sqes == 32 || c.sqes == 64 || c.sqes == 128) &&
           (c.count == Capacity(c.sqes) || c.count == 1600) && c.diag <= 1;
}
#undef ISSUE_FN

// All timestamps/durations are raw SYS_CNT ticks. All fields are uint64_t
// for a stable little-endian D2H record. One private result per AIV.
struct alignas(64) Result {
    uint64_t start, firstEnd, lastIssue, end;
    uint64_t issueSpans, wait, markerSpans, fullSpans;
    uint64_t build, sqWrite, barriers, doorbell;
    uint64_t firstBell, minBell, maxBell, fullSubmit;
    uint64_t worker, status, posted, retired;
    uint64_t payloads, measuredSqes, fullPosts, peak;
    uint64_t mainWorkers, size, sqes, count;
    uint64_t diag, fullMeasured, firstBuildStart, lastBellEnd;
};
static_assert(sizeof(Result) == 256, "issue32 record ABI");
} // namespace issue32
