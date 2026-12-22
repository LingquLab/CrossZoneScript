// Copyright (c) 2026 TileXR Project.
#pragma once
#include <cstdint>

namespace rr32 {
constexpr uint32_t channels = 32, perChannel = 1600, total = 51200, bytes = 512, stride = 4096;
constexpr uint32_t batch = 128, window = 2, capacity = batch - 1;
constexpr uint32_t batches = (perChannel + capacity - 1) / capacity;
constexpr uint32_t entries = perChannel + batches;
constexpr uint32_t totalBatches = channels * batches, totalEntries = total + totalBatches;
static_assert(channels * perChannel == total && batches == 13 && perChannel % capacity == 76,
              "fixed equal partitions with a 76-copy tail");

struct alignas(64) Sample {
    uint64_t start, end, filled, drain;
    uint32_t status, begin, count, worker;
    uint32_t posted, retired, peak, reserved;
};
static_assert(sizeof(Sample) == 64, "one cache line per worker");

#ifdef __CCE_IS_AICORE__
#define RR_INLINE __aicore__ inline
#else
#define RR_INLINE inline
#endif
RR_INLINE bool Valid(uint32_t workers, bool warm)
{
    return workers == 4 || workers == 8 || workers == 32 ||
           (warm ? (workers == 1 || workers == 2) : workers == 16);
}
#undef RR_INLINE
} // namespace rr32
