#pragma once
#include <cstddef>
#include <cstdint>
#include <limits>

namespace TileXRAllGather {
// Host-only, checked layout for one input and rank-ordered output slots.
// Keep localAddressSpan zero: the existing caller allocates split TX/RX areas.
template <typename Layout>
bool CalculateLayout(uint64_t wqeBytes, uint32_t repeat, uint32_t ranks,
    uint64_t reservedBytes, Layout& layout)
{
    const uint64_t maximum = static_cast<uint64_t>(std::numeric_limits<size_t>::max());
    if (wqeBytes == 0U || repeat == 0U || ranks < 2U ||
        wqeBytes > maximum / repeat) return false;
    const uint64_t input = wqeBytes * repeat;
    if (input > maximum / ranks) return false;
    const uint64_t output = input * ranks;
    if (input > maximum - output || reservedBytes > maximum - input - output) return false;
    layout = {};
    layout.payloadPerLane = input;
    layout.payloadPerPeer = input;
    layout.sourceSpanPerLane = input;
    layout.destinationSpanPerLane = input;
    layout.sourceSpanPerPeer = input;
    layout.destinationSpanPerPeer = input;
    layout.txAddressSpan = input;
    layout.rxAddressSpan = output;
    layout.localAddressSpan = 0U;
    return true;
}
}
