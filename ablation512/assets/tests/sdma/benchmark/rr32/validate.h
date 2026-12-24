// Copyright (c) 2026 TileXR Project.
#pragma once
#include <algorithm>
#include <cstring>
#include <tilexr/comm/sdma/a5_types.h>
#include "contract.h"

namespace rr32 {
struct Span {
    uint64_t first, last, fastest, slowest, overlap;
};

// Main overlap is the common interval from all workers filling their
// windows until any queue drains. This is software evidence only.
inline bool CheckSamples(const Sample* samples, uint32_t n, bool warm, Span& result)
{
    if (!samples || !Valid(n, warm)) return false;
    uint64_t latest = 0, earliest = UINT64_MAX;
    result = {UINT64_MAX, 0, UINT64_MAX, 0, 0};
    for (uint32_t i = 0; i < n; ++i) {
        const auto& s = samples[i];
        if (s.status || s.worker != i || s.count != channels / n || s.begin != i * s.count ||
            !s.start || s.start >= s.end) return false;
        if (!warm && (s.posted != s.count * batches || s.retired != s.posted ||
                      s.peak != s.count * window || s.filled < s.start ||
                      s.drain <= s.filled || s.drain > s.end)) return false;
        latest = std::max(latest, warm ? s.start : s.filled);
        earliest = std::min(earliest, warm ? s.end : s.drain);
        result.first = std::min(result.first, s.start);
        result.last = std::max(result.last, s.end);
        result.fastest = std::min(result.fastest, s.end - s.start);
        result.slowest = std::max(result.slowest, s.end - s.start);
    }
    if (earliest > latest) result.overlap = earliest - latest;
    return warm || result.overlap > 0;
}

using Workspace = TileXR::detail::A5SdmaWorkspace;
inline bool CheckWarm(const Workspace& before, const Workspace& after)
{
    if (std::memcmp(&before, &after, sizeof(before))) return false;
    for (uint32_t i = 0; i < channels; ++i) {
        const auto& c = before.channels[i];
        if (!c.sqBase || !c.rtsqAddress || c.depth <= window * batch ||
            c.head != c.tail || c.tail >= c.depth || c.outstanding) return false;
        for (uint32_t j = 0; j < i; ++j)
            if (before.channels[j].sqBase == c.sqBase ||
                before.channels[j].rtsqAddress == c.rtsqAddress) return false;
    }
    return true;
}

inline bool CheckQueues(const Workspace& before, const Workspace& after)
{
    for (uint32_t i = 0; i < channels; ++i) {
        const auto& a = before.channels[i];
        const auto& b = after.channels[i];
        uint32_t gen = a.generation;
        for (uint32_t k = 0; k < batches; ++k) gen = TileXR::detail::A5SdmaNextGeneration(gen);
        if (a.depth <= window * batch || a.tail >= a.depth || a.head != a.tail || a.outstanding ||
            a.depth != b.depth || a.sqBase != b.sqBase ||
            b.tail != (uint64_t(a.tail) + entries) % a.depth || b.head != b.tail ||
            b.outstanding || b.generation != gen || b.taskId != ((a.taskId + entries) & 65535U))
            return false;
    }
    return true;
}
} // namespace rr32
