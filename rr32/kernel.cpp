// Copyright (c) 2026 TileXR Project.
#include "kernel_operator.h"
#include <tilexr/comm/sdma/device/api.h>
#include "round_robin.h"

namespace rr32 {
static_assert(total == 51200 && totalEntries == 51616 && totalBatches == 416,
              "rr32 requires the 51200-copy host and device contract");
__aicore__ inline void Save(GM_ADDR output, const Sample& s)
{
    __gm__ Sample* out = reinterpret_cast<__gm__ Sample*>(output) + s.worker;
    out->start = s.start;
    out->end = s.end;
    out->filled = s.filled;
    out->drain = s.drain;
    out->worker = s.worker;
    out->begin = s.begin;
    out->count = s.count;
    out->posted = s.posted;
    out->retired = s.retired;
    out->peak = s.peak;
    out->status = s.status;
    out->reserved = 0;
    pipe_barrier(PIPE_ALL);
    TileXR::detail::A5SdmaCleanCacheLine(reinterpret_cast<__gm__ uint8_t*>(out));
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}
} // namespace rr32

extern "C" __global__ __aicore__ void rr32_warm(GM_ADDR comm, GM_ADDR output, uint32_t workers)
{
    const uint32_t id = AscendC::GetBlockIdx();
    if (!rr32::Valid(workers, true) || id >= workers) return;
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> buffer;
    pipe.InitBuffer(buffer, 64U);
    rr32::Sample s{};
    s.worker = id;
    s.count = rr32::channels / workers;
    s.begin = id * s.count;
    s.start = AscendC::GetSystemCycle();
    s.status = TileXR::SDMAPrewarmSqRange(reinterpret_cast<__gm__ const TileXR::CommArgs*>(comm),
                                         s.begin, s.count, buffer.Get<uint8_t>()) ? 0U : 1U;
    s.end = AscendC::GetSystemCycle();
    rr32::Save(output, s);
}

extern "C" __global__ __aicore__ void rr32_main(GM_ADDR ws, GM_ADDR scratch, GM_ADDR requests,
                                                GM_ADDR output, uint32_t workers)
{
    const uint32_t id = AscendC::GetBlockIdx();
    if (!rr32::Valid(workers, false) || id >= workers) return;
    rr32::Sample s{};
    s.worker = id;
    s.start = AscendC::GetSystemCycle();
    s.status = rr32::Run(ws, scratch, reinterpret_cast<__gm__ const TileXR::SDMABatchCopy*>(requests),
                         id, workers, s);
    s.end = AscendC::GetSystemCycle();
    rr32::Save(output, s);
}
