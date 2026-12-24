/*
 * Copyright (c) 2026 TileXR Project.
 * 计数器校准：单AIV等待给定SYS_CNT跨度，和设备事件作带截距拟合；不创建SDMA队列。
 */
#include "kernel_operator.h"
#include <tilexr/comm/sdma/device/a5.h>
extern "C" __global__ __aicore__ void issue32_clock(GM_ADDR output, uint64_t ticks)
{
    if (AscendC::GetBlockIdx() != 0) return;
    const uint64_t first = AscendC::GetSystemCycle();
    uint64_t last = first;
    do { last = AscendC::GetSystemCycle(); } while (last - first < ticks);
    __gm__ uint64_t* words = reinterpret_cast<__gm__ uint64_t*>(output);
    words[0] = first; words[1] = last; words[2] = ticks; words[3] = 0;
    pipe_barrier(PIPE_ALL);
    TileXR::detail::A5SdmaCleanCacheLine(output);
    pipe_barrier(PIPE_ALL); dsb(DSB_DDR);
}
