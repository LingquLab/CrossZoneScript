#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <vector>
#define __gm__
#define __simt_vf__
#define __aicore__
#define LAUNCH_BOUND(n)
struct { uint32_t x; } threadIdx;
static uint8_t TileXRRoundByte(uint32_t rank, uint64_t offset, uint32_t epoch)
{
    return static_cast<uint8_t>(rank * 17U + offset * 13U + epoch * 7U);
}
#include "allgather_payload.h"
#include "allgather_host_layout.h"
struct Layout {
 uint64_t payloadPerLane,payloadPerPeer,sourceSpanPerLane,destinationSpanPerLane;
 uint64_t sourceSpanPerPeer,destinationSpanPerPeer,txAddressSpan,rxAddressSpan,localAddressSpan;
};

int main()
{
    Layout layout{};
    assert(TileXRAllGather::CalculateLayout(7168U, 7021U, 16U, 4096U, layout));
    assert(layout.txAddressSpan == 50326528U && layout.rxAddressSpan == 805224448U);
    assert(layout.localAddressSpan == 0U && layout.payloadPerPeer == 50326528U);
    assert(!TileXRAllGather::CalculateLayout(0U, 7021U, 16U, 0U, layout));
    assert(!TileXRAllGather::CalculateLayout(7168U, 0U, 16U, 0U, layout));
    assert(!TileXRAllGather::CalculateLayout(7168U, 7021U, 1U, 0U, layout));
    assert(!TileXRAllGather::CalculateLayout(UINT64_MAX, 2U, 16U, 0U, layout));
    assert(!TileXRAllGather::CalculateLayout(UINT64_MAX / 16U, 1U, 16U, 0U, layout));
    assert(!TileXRAllGather::CalculateLayout(1U, 1U, 16U, UINT64_MAX, layout));
    constexpr uint32_t blocks = 19U;
    for (const uint32_t ranks : {2U, 4U, 16U}) {
        for (const uint64_t span : {1ULL, 13ULL, 256ULL, 21504ULL}) {
            const uint64_t tx = 64U, rx = tx + span + 64U;
            const uint64_t end = rx + ranks * span;
            std::vector<std::vector<uint8_t>> buffers(ranks,
                std::vector<uint8_t>(end + 64U, 0xa5U));
            std::vector<uint32_t> errors(blocks * 32U, 0U);
            auto payload = [&](bool prepare, uint32_t rank, uint32_t epoch) {
                for (uint32_t block = 0U; block < blocks; ++block) {
                    for (threadIdx.x = 0U; threadIdx.x < 32U; ++threadIdx.x) {
                        if (prepare) TileXRAllGatherRoundPayload<true>(
                            buffers[rank].data(), tx, rx, span, rank, ranks,
                            std::min(ranks, 8U), true, epoch, block, blocks, errors.data());
                        else TileXRAllGatherRoundPayload<false>(
                            buffers[rank].data(), tx, rx, span, rank, ranks,
                            std::min(ranks, 8U), true, epoch, block, blocks, errors.data());
                    }
                }
                return std::all_of(errors.begin(), errors.end(), [](uint32_t e) { return e == 0U; });
            };
            for (const uint32_t epoch : {1U, 2U, 259U}) {
                for (uint32_t rank = 0U; rank < ranks; ++rank) assert(payload(true, rank, epoch));
                for (uint32_t destination = 0U; destination < ranks; ++destination) {
                    for (uint32_t source = 0U; source < ranks; ++source) {
                        if (source != destination) std::memcpy(
                            buffers[destination].data() + rx + source * span,
                            buffers[source].data() + tx, span);
                    }
                    // The self slot must fail before its real input copy.
                    assert(!payload(false, destination, epoch));
                    for (uint32_t copyBlock = 0U; copyBlock < blocks; ++copyBlock)
                        for (threadIdx.x = 0U; threadIdx.x < 32U; ++threadIdx.x)
                            TileXRAllGatherSelfCopy(buffers[destination].data(), tx, rx, span, destination, copyBlock, blocks);
                    assert(payload(false, destination, epoch));
                    auto& data = buffers[destination];
                    for (uint64_t i = 0U; i < span; ++i)
                        assert(data[tx + i] == TileXRRoundByte(destination, i, epoch));
                    for (const auto& range : {std::pair<uint64_t,uint64_t>{0U,tx}, {tx+span,rx}, {end,end+64U}})
                        for (uint64_t i = range.first; i < range.second; ++i) assert(data[i] == 0xa5U);
                    data[rx] ^= 1U;
                    assert(!payload(false, destination, epoch));
                    data[rx] ^= 1U;
                    // A stale prior epoch cannot satisfy a new round's data contract.
                    assert(!payload(false, destination, epoch + 1U));
                }
            }
        }
    }
    // Change the input tag between blocks. Any cross-block overlap would then
    // overwrite a prior tag and increment that byte's write count twice.
    for (const uint64_t span : {13ULL, 256ULL, 65536ULL}) {
        const uint64_t tx = 64U, rx = tx + span + 64U;
        std::vector<uint8_t> data(rx + span + 64U, 0xffU);
        std::vector<uint32_t> writes(span, 0U);
        for (uint32_t block = 0U; block < blocks; ++block) {
            std::fill(data.begin() + tx, data.begin() + tx + span, static_cast<uint8_t>(block + 1U));
            const std::vector<uint8_t> before(data.begin() + rx, data.begin() + rx + span);
            for (threadIdx.x = 0U; threadIdx.x < 32U; ++threadIdx.x)
                TileXRAllGatherSelfCopy(data.data(), tx, rx, span, 0U, block, blocks);
            for (uint64_t i = 0U; i < span; ++i) {
                if (data[rx + i] != before[i]) ++writes[i];
                assert(writes[i] <= 1U);
            }
        }
        for (const uint32_t count : writes) assert(count == 1U);
    }
    std::cout << "PASS: partition, one-input fanout, self copy, tails, guards, corruption, epochs\n";
}
