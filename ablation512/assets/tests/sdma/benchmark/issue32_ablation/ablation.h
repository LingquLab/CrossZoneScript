// Copyright (c) 2026 TileXR Project.
#pragma once
#include "../issue32/contract.h"

namespace issue32 {
enum Mode : uint32_t { B0, A1, A2, A3, B0_batch, M1, M2 };
constexpr uint32_t imageEntries = 1613, scratchBytes = channels * 256;
struct alignas(64) Ticket {
    uint64_t sq, scratch, requests, bell;
    uint32_t stream, task, tail, generation, depth, id, mode, ready;
};
static_assert(sizeof(Ticket) == 64, "one private line per queue");
constexpr uint32_t imageOffset = scratchBytes + channels * sizeof(Ticket);
constexpr uint32_t arenaBytes = imageOffset + channels * imageEntries * 64;
#ifdef __CCE_IS_AICORE__
__aicore__
#endif
inline bool Allowed(const Config& c, uint32_t mode)
{
    if (c.size != 512 || c.diag > 1) return false;
    if (mode <= A3) return c.workers == 32 && c.sqes == 1 && c.count == 1;
    return mode <= M2 && (c.workers == 8 || c.workers == 32) &&
           c.sqes == 128 && c.count == 1600;
}
} // namespace issue32
