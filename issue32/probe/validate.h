// Copyright (c) 2026 TileXR Project.
#pragma once
#include <algorithm>
#include <tilexr/comm/sdma/a5_types.h>
#include "contract.h"

namespace issue32 {
using Workspace = TileXR::detail::A5SdmaWorkspace;
struct Summary {
    uint64_t firstWave, e2e, issue, wait, control, submitTotal, posts, data, sqes;
};

inline bool Check(const Config& c, const Result* rows, const Workspace& before,
                  const Workspace& after, Summary& s)
{
    if (!Valid(c) || !rows) return false;
    s = {};
    const uint32_t width = channels / c.workers;
    const uint32_t rounds = Rounds(c), entries = c.count + rounds;
    uint64_t start = UINT64_MAX, firstEnd = 0, end = 0;
    for (uint32_t i = 0; i < channels; ++i) {
        const auto& a = before.channels[i];
        const auto& b = after.channels[i];
        uint32_t gen = a.generation;
        for (uint32_t j = 0; j < rounds; ++j) gen = TileXR::detail::A5SdmaNextGeneration(gen);
        if (a.depth <= window * limit || a.tail >= a.depth || a.head != a.tail || a.outstanding ||
            a.depth != b.depth || a.sqBase != b.sqBase || b.head != b.tail || b.outstanding ||
            b.tail != (uint64_t(a.tail) + entries) % a.depth || b.generation != gen ||
            b.taskId != ((a.taskId + entries) & 65535U)) return false;
    }
    for (uint32_t id = 0; id < c.workers; ++id) {
        const auto& r = rows[id];
        if (r.status || r.worker != id || r.mainWorkers != c.workers || r.size != c.size ||
            r.sqes != c.sqes || r.count != c.count || r.diag != c.diag ||
            !r.start || r.start >= r.firstEnd || r.firstEnd > r.lastIssue || r.lastIssue >= r.end ||
            r.posted != width * rounds || r.retired != r.posted || r.payloads != c.count * width ||
            r.peak != width * std::min(rounds, window) ||
            r.measuredSqes != r.payloads + (c.sqes == 1 ? 0 : r.posted) ||
            r.fullPosts != width * (c.count / Capacity(c.sqes)) ||
            r.fullMeasured != c.sqes * r.fullPosts || !r.fullSpans || r.fullSpans > r.issueSpans ||
            (r.markerSpans > 0) != (c.sqes == 1) || !r.wait ||
            r.issueSpans + r.wait + r.markerSpans > r.end - r.start) return false;
        const uint64_t submit = r.build + r.sqWrite + r.barriers + r.doorbell;
        if (c.diag) {
            if (!submit || submit > r.issueSpans || r.fullSubmit > r.fullSpans ||
                r.fullSubmit > submit || r.firstBuildStart < r.start ||
                r.lastBellEnd > r.lastIssue || r.firstBuildStart >= r.lastBellEnd ||
                r.firstBell < r.minBell || r.firstBell > r.maxBell ||
                r.doorbell < r.minBell * r.posted || r.doorbell > r.maxBell * r.posted) return false;
        } else if (submit || r.fullSubmit || r.firstBuildStart || r.lastBellEnd) return false;
        start = std::min(start, r.start);
        firstEnd = std::max(firstEnd, r.firstEnd);
        end = std::max(end, r.end);
        s.issue += r.issueSpans;
        s.wait += r.wait;
        s.control += r.markerSpans;
        s.submitTotal += submit;
        s.posts += r.posted;
        s.data += r.payloads;
        s.sqes += r.measuredSqes;
    }
    s.firstWave = firstEnd - start;
    s.e2e = end - start;
    return true;
}
} // namespace issue32
