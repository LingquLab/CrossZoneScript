#pragma once

// The existing pre-transfer barriers publish the prepared input. Each block
// copies a disjoint range into the self slot while communication remains free
// to write the other source-rank slots.
__simt_vf__ __aicore__ LAUNCH_BOUND(32) inline void TileXRAllGatherSelfCopy(
    __gm__ uint8_t* base, uint64_t txOffset, uint64_t rxOffset,
    uint64_t span, uint32_t rank, uint32_t block, uint32_t blocks)
{
    if (blocks == 0U || block >= blocks) return;
    const uint32_t lane = static_cast<uint32_t>(threadIdx.x);
    const uint64_t selfOffset = rxOffset + static_cast<uint64_t>(rank) * span;
    if (((txOffset | selfOffset | span) & 7U) != 0U) {
        const uint64_t first = static_cast<uint64_t>(block) * 32U + lane;
        const uint64_t stride = static_cast<uint64_t>(blocks) * 32U;
        for (uint64_t i = first; i < span; i += stride) {
            base[selfOffset + i] = base[txOffset + i];
        }
        return;
    }
    auto source = reinterpret_cast<__gm__ const uint64_t*>(base + txOffset);
    auto destination = reinterpret_cast<__gm__ uint64_t*>(base + selfOffset);
    const uint64_t words = span / sizeof(uint64_t);
    const uint64_t width = static_cast<uint64_t>(blocks) * 32U;
    const uint64_t blockWords = ((words + width - 1U) / width) * 32U;
    const uint64_t begin = static_cast<uint64_t>(block) * blockWords;
    const uint64_t limit = begin + blockWords < words ? begin + blockWords : words;
    for (uint64_t i = begin + lane; i < limit; i += 32U) {
        destination[i] = source[i];
    }
}
