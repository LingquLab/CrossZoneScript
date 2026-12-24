/*
 * Ascend950DT 6-step SDMA benchmark: prewarm and clock-calibration kernels.
 */

#ifndef PTO_NPU_TPREFETCH_ASYNC_HPP
#define PTO_NPU_TPREFETCH_ASYNC_HPP
#endif

#include "kernel_operator.h"
#include "tilexr_sdma.h"

namespace {

__aicore__ inline void CleanGmRange(__gm__ uint8_t* ptr, uint64_t bytes)
{
    if (ptr == nullptr || bytes == 0ULL) {
        return;
    }
    const uint64_t rawStart = reinterpret_cast<uint64_t>(ptr);
    const uint64_t start = rawStart & ~63ULL;
    const uint64_t end = (rawStart + bytes + 63ULL) & ~63ULL;
    pipe_barrier(PIPE_ALL);
    for (uint64_t addr = start; addr < end; addr += 64ULL) {
        TileXR::detail::A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(addr));
    }
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}

} // namespace

extern "C" __global__ __aicore__ void sdma_prewarm_kernel(
    GM_ADDR commArgsGM,
    GM_ADDR statsGM,
    uint64_t channelCount)
{
    if ASCEND_IS_AIV {
        if (AscendC::GetBlockIdx() != 0) {
            return;
        }
        __gm__ uint64_t* stats = reinterpret_cast<__gm__ uint64_t*>(statsGM);
        stats[0] = 99ULL;
        stats[1] = static_cast<uint64_t>(AscendC::GetSystemCycle());
        stats[2] = 0ULL;
        stats[3] = 0ULL;

        AscendC::TPipe pipe;
        AscendC::TBuf<AscendC::TPosition::VECCALC> buffer;
        pipe.InitBuffer(buffer, 256U);
        const bool ok = TileXR::SDMAPrewarmSqPages(
            reinterpret_cast<__gm__ TileXR::CommArgs*>(commArgsGM),
            static_cast<uint32_t>(channelCount),
            buffer.Get<uint8_t>());

        stats[2] = static_cast<uint64_t>(AscendC::GetSystemCycle());
        stats[3] = channelCount;
        stats[0] = ok ? 0ULL : 1ULL;
        CleanGmRange(reinterpret_cast<__gm__ uint8_t*>(stats), 64ULL);
    }
}

extern "C" __global__ __aicore__ void sdma_clock_cal_kernel(
    GM_ADDR statsGM,
    uint64_t spinCycles)
{
    if ASCEND_IS_AIV {
        if (AscendC::GetBlockIdx() != 0) {
            return;
        }
        __gm__ uint64_t* stats = reinterpret_cast<__gm__ uint64_t*>(statsGM);
        const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        while (static_cast<uint64_t>(AscendC::GetSystemCycle()) - t0 < spinCycles) {
            __asm__ __volatile__("");
        }
        const uint64_t t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        stats[0] = 0ULL;
        stats[1] = t0;
        stats[2] = t1;
        stats[3] = t1 - t0;
        CleanGmRange(reinterpret_cast<__gm__ uint8_t*>(stats), 64ULL);
    }
}
