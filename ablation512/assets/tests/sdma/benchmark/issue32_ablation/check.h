// Copyright (c) 2026 TileXR Project.
#pragma once
#include <cstring>
#include "ablation.h"
#include "../issue32/validate.h"
#include <tilexr/comm/sdma/device/batch.h>

namespace issue32 {
// Supply host snapshots and the original device addresses (not the host copies).
inline bool CheckPrep(const Config& c, uint32_t mode, const Workspace& ws,
                      const void* snapshot, size_t bytes, uint64_t arenaVA,
                      const TileXR::SDMABatchCopy* req, size_t items, uint64_t reqVA)
{
    using namespace TileXR::detail;
    if (!Allowed(c, mode) || (mode != A3 && mode != M2) || !snapshot ||
        bytes != arenaBytes || !arenaVA || (arenaVA & 63U) || !reqVA ||
        !req || items != c.count * channels) return false;
    const auto* p = static_cast<const uint8_t*>(snapshot);
    for (uint32_t j = 0; j < scratchBytes; ++j) if (p[j]) return false;
    for (uint32_t id = 0; id < channels; ++id) {
        const auto& ch = ws.channels[id];
        Ticket t{};
        std::memcpy(&t, p + scratchBytes + id * sizeof(t), sizeof(t));
        if (ch.outstanding || ch.head != ch.tail || ch.tail >= ch.depth || ch.depth <= window * limit ||
            t.ready != 1 || t.mode != mode || t.id != id || t.sq != ch.sqBase ||
            t.scratch != arenaVA || t.requests != reqVA || t.bell != ch.rtsqAddress ||
            t.stream != ch.streamId || t.task != ch.taskId || t.tail != ch.tail ||
            t.generation != ch.generation || t.depth != ch.depth) return false;
        uint32_t k = 0;
        for (uint32_t j = 0; j < c.count; ++j) {
            const auto& d = req[id * c.count + j];
            if (d.bytes != 512 || d.reserved || !d.src || !d.dst ||
                d.src > UINT64_MAX - 512 || d.dst > UINT64_MAX - 512) return false;
            if (mode == A3) continue; // No host read of the actual SQ.
            const bool last = (j + 1) % 127 == 0 || j + 1 == c.count;
            for (uint32_t marker = 0; marker <= static_cast<uint32_t>(last); ++marker) {
                const uint64_t line = arenaVA + id * 256 + ((j / 127) % 2) * 128;
                const uint64_t src = marker ? line : d.src, dst = marker ? line + 64 : d.dst;
                A5SdmaSqe s{};
                s.typeLockUnlock = 11;
                s.rtStreamId = static_cast<uint16_t>(ch.streamId);
                s.taskId = static_cast<uint16_t>(ch.taskId + k);
                s.kernelCredit = 254;
                s.transferFlags = 0xf00;
                s.mpamFlags = 6U << 3;
                s.srcAddressLow = static_cast<uint32_t>(src);
                s.srcAddressHigh = static_cast<uint32_t>(src >> 32);
                s.dstAddressLow = static_cast<uint32_t>(dst);
                s.dstAddressHigh = static_cast<uint32_t>(dst >> 32);
                s.length = marker ? 64 : 512;
                if (k >= imageEntries ||
                    std::memcmp(&s, p + imageOffset + (id * imageEntries + k) * 64, 64)) return false;
                ++k;
            }
        }
        if (mode == M2 && k != imageEntries) return false;
    }
    return true;
}
} // namespace issue32
