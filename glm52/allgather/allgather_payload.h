#pragma once
#include "allgather_self_copy.h"

// TileXRRoundByte is provided by the existing alltoall_rounds.h. The same
// epoch pattern is used for every destination; output slots use source rank.
template <bool Prepare>
__simt_vf__ __aicore__ LAUNCH_BOUND(32) inline void TileXRAllGatherRoundPayload(
    __gm__ uint8_t* base, uint64_t txOffset, uint64_t rxOffset, uint64_t span,
    uint32_t rank, uint32_t rankSize, uint32_t localSize, bool fullmesh,
    uint32_t epoch, uint32_t block, uint32_t blocks, __gm__ uint32_t* errors)
{
    const uint32_t lane = static_cast<uint32_t>(threadIdx.x);
    uint32_t error = 0U;
    if (!fullmesh || localSize == 0U || blocks == 0U || rank >= rankSize) {
        errors[block * 32U + lane] = UINT32_C(0xffffffff);
        return;
    }
    const uint64_t first = static_cast<uint64_t>(block) * 32U + lane;
    const uint64_t stride = static_cast<uint64_t>(blocks) * 32U;
    if constexpr (Prepare) {
        for (uint64_t i = first; i < span; i += stride) {
            base[txOffset + i] = TileXRRoundByte(rank, i, epoch);
        }
    }
    for (uint32_t source = 0U; source < rankSize; ++source) {
        for (uint64_t i = first; i < span; i += stride) {
            const uint8_t expected = TileXRRoundByte(source, i, epoch);
            const uint64_t index = rxOffset + static_cast<uint64_t>(source) * span + i;
            if constexpr (Prepare) {
                base[index] = static_cast<uint8_t>(expected ^ 0xffU);
            } else {
                const uint32_t observed = base[index];
                if (observed != expected && error == 0U) {
                    error = 1U | (observed << 8U) |
                        (static_cast<uint32_t>(expected) << 16U) | (source << 24U);
                }
            }
        }
    }
    errors[block * 32U + lane] = error;
}
