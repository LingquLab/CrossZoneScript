#pragma once

// Run only after the existing pre-transfer local/rank barriers. Input has then
// been prepared by every local block. This is a real copy of the self input.
__simt_vf__ __aicore__ LAUNCH_BOUND(32) inline void TileXRAllGatherSelfCopy(
    __gm__ uint8_t* base, uint64_t txOffset, uint64_t rxOffset,
    uint64_t span, uint32_t rank)
{
    const uint32_t lane = static_cast<uint32_t>(threadIdx.x);
    const uint64_t selfOffset = rxOffset + static_cast<uint64_t>(rank) * span;
    if (((txOffset | selfOffset | span) & 7U) != 0U) {
        for (uint64_t i = lane; i < span; i += 32U) {
            base[selfOffset + i] = base[txOffset + i];
        }
        return;
    }
    auto source = reinterpret_cast<__gm__ const uint64_t*>(base + txOffset);
    auto destination = reinterpret_cast<__gm__ uint64_t*>(
        base + rxOffset + static_cast<uint64_t>(rank) * span);
    for (uint64_t i = lane; i < span / sizeof(uint64_t); i += 32U) {
        destination[i] = source[i];
    }
    for (uint64_t i = (span / sizeof(uint64_t)) * sizeof(uint64_t) + lane;
         i < span; i += 32U) {
        base[rxOffset + static_cast<uint64_t>(rank) * span + i] = base[txOffset + i];
    }
}
