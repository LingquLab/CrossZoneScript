/*
 * Copyright (c) 2026 TileXR Project.
 * 读取统一 profiling SDK 已核验的单轮物理环发送区间和同代时钟快照。
 * 在 Host 上复用 Device 整数时钟换算，输出各卡各组首个门铃相对公共目标的上下界。
 */
#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <tilexr/diagnostics/device/clock.h>

namespace {
constexpr int kRanks = 64;
constexpr int kGroups = 4;
constexpr int kRoutes = 2;
constexpr int kLanes = 16;

struct Span {
    int count = 0;
    int64_t firstBegin = INT64_MAX;
    int64_t firstEnd = INT64_MAX;
    int64_t lastEnd = 0;

    void Add(int64_t begin, int64_t end)
    {
        ++count;
        firstBegin = std::min(firstBegin, begin);
        firstEnd = std::min(firstEnd, end);
        lastEnd = std::max(lastEnd, end);
    }
};

bool Analyze()
{
    int64_t base, iteration, first, gap;
    if (!(std::cin >> base >> iteration >> first >> gap) ||
        base <= 0 || iteration < 0 || first <= 0 || gap <= 0 ||
        gap > (INT64_MAX - first) / 3) return false;
    const int64_t period = first + 3 * gap;
    if (iteration > (INT64_MAX - base) / period) return false;
    const int64_t start = base + iteration * period;
    if (start > INT64_MAX - (period - gap)) return false;
    const int64_t targets[] = {start, start + first, start + first + gap, start + first + 2 * gap};

    std::array<TileXR::TileXRClockDeviceModel, kRanks> models {};
    for (int i = 0; i < kRanks; ++i) {
        int rank;
        auto &m = models[i];
        if (!(std::cin >> rank >> m.version >> m.localAnchor >> m.referenceAnchor >>
              m.rateCorrectionQ32 >> m.cyclesPerSecond) || rank != i ||
            m.cyclesPerSecond != models[0].cyclesPerSecond) return false;
    }

    // 每个 peer 必须有主路，跨机还必须有次路。机内次路虽有空打点，但没有门铃。
    bool seen[kRanks][kRanks][kRoutes] {};
    Span spans[kRanks][kGroups][3] {};
    for (int i = 0; i < kRanks * (63 + 56); ++i) {
        int rank, core, peer;
        uint64_t begin, end;
        if (!(std::cin >> rank >> core >> peer >> begin >> end) ||
            rank < 0 || rank >= kRanks || peer < 0 || peer >= kRanks || rank == peer ||
            core < 0 || core >= kRoutes * kLanes || !begin || begin > end) return false;
        const bool remote = rank / 8 != peer / 8;
        const int route = core / kLanes;
        const int forward = (peer - rank + kRanks) % kRanks;
        const int distance = std::min(forward, kRanks - forward);
        const int group = (distance - 1) / 8;
        const int lane = (forward > 32 ? 8 : 0) + (distance - 1) % 8;
        if (core % kLanes != lane || (!remote && route) || seen[rank][peer][route]) return false;
        seen[rank][peer][route] = true;
        int64_t lo = 0, hi = 0;
        if (TileXR::TileXRClockCorrectDeviceCycle(models[rank], begin, lo) ||
            TileXR::TileXRClockCorrectDeviceCycle(models[rank], end, hi) || lo < 0 || hi < lo)
            return false;
        spans[rank][group][0].Add(lo, hi);
        if (remote) spans[rank][group][1 + route].Add(lo, hi);
    }
    std::cin >> std::ws;
    if (!std::cin.eof()) return false;
    const char *names[] = {"all", "remote_primary", "remote_secondary"};
    std::cout << "rank,group,scope,count,target,first_begin_delta,first_end_delta,last_end_delta,hz\n";
    for (int r = 0; r < kRanks; ++r) {
        for (int g = 0; g < kGroups; ++g) {
            for (int j = 0; j < 3; ++j) {
                const auto &s = spans[r][g][j];
                std::cout << r << ',' << g << ',' << names[j] << ',' << s.count << ','
                          << targets[g] << ',' << s.firstBegin - targets[g] << ','
                          << s.firstEnd - targets[g] << ',' << s.lastEnd - targets[g] << ','
                          << models[r].cyclesPerSecond << '\n';
            }
        }
    }
    return std::cout.good();
}
} // namespace

int main()
{
    if (Analyze()) return 0;
    std::cerr << "请检查公共计划、64 份模型以及 7616 个物理发送区间的覆盖和格式。\n";
    return 1;
}
