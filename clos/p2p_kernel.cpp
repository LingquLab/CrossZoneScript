/*
 * Copyright (c) 2026 TileXR Project.
 * 将调用方的本地输入经 UB 写入远端 IPC 窗口；各 AIV 负责不重叠且 32B 对齐的分片。
 * 本 kernel 不创建通信资源，MTE2/MTE3 事件保护同一个 UB buffer 的复用。
 */
#include "kernel_operator.h"

extern "C" __global__ __aicore__ void clos_p2p_kernel(
    GM_ADDR source, GM_ADDR destination, uint64_t bytes, uint32_t loops)
{
    if constexpr (g_coreType == AscendC::AIV) {
        constexpr uint32_t chunkWords = 16384;
        AscendC::TPipe pipe;
        AscendC::TBuf<AscendC::QuePosition::VECCALC> buffer;
        pipe.InitBuffer(buffer, chunkWords * sizeof(uint32_t));
        auto local = buffer.Get<uint32_t>();
        const uint64_t words = bytes / sizeof(uint32_t);
        const uint64_t perBlock = words / AscendC::GetBlockNum();
        const uint64_t begin = perBlock * AscendC::GetBlockIdx();
        AscendC::GlobalTensor<uint32_t> input;
        AscendC::GlobalTensor<uint32_t> output;
        input.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t*>(source) + begin, perBlock);
        output.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t*>(destination) + begin, perBlock);
        for (uint32_t iteration = 0; iteration < loops; ++iteration) {
            for (uint64_t offset = 0; offset < perBlock; offset += chunkWords) {
                const uint32_t count = static_cast<uint32_t>(
                    perBlock - offset < chunkWords ? perBlock - offset : chunkWords);
                AscendC::DataCopy(local, input[offset], count);
                AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                AscendC::DataCopy(output[offset], local, count);
                AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
            }
        }
        AscendC::PipeBarrier<PIPE_ALL>();
    }
}
