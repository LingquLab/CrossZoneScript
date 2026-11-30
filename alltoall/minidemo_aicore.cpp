/* Fixed-input AICore probes for the simulator's queue, UB and SDMA paths. */
#include "kernel_operator.h"

#ifndef PROBE_KIND
#error "Select the simulator probe"
#endif

namespace {
constexpr uint64_t StateAddress = 0x1b0005000ULL;
constexpr uint64_t ResultAddress = 0x100000200ULL;
}

#if PROBE_KIND == 1
#include "alltoall_a5_queue_state.h"

extern "C" __global__ __aicore__ void tilexr_sst_minidemo()
{
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> read, write, output;
    pipe.InitBuffer(read, 64U);
    pipe.InitBuffer(write, 64U);
    pipe.InitBuffer(output, 32U);
    auto state = reinterpret_cast<__gm__ uint32_t *>(StateAddress);
    auto readBuffer = read.Get<uint32_t>();
    auto writeBuffer = write.Get<uint32_t>();
    auto result = output.Get<uint32_t>();
    for (uint32_t value = 0; value < 3U; ++value) {
#if PROBE_MODE
        if (value != 0U) {
            TileXRGrouped::StoreQueueState(state, value, writeBuffer);
        }
        result.SetValue(value, TileXRGrouped::LoadQueueState(state, readBuffer));
#else
        if (value != 0U) {
            st_dev(value, state, 0);
        }
        result.SetValue(value, ld_dev(state, 0));
        TileXRGrouped::LoadQueueState(state, readBuffer);
#endif
    }
    result.SetValue(3, TileXRGrouped::LoadQueueState(state, readBuffer));
    AscendC::GlobalTensor<uint32_t> gm;
    gm.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(ResultAddress), 8U);
    const AscendC::DataCopyExtParams copy {1U, 16U, 0U, 0U, 0U};
    TileXRGrouped::StateEvent<AscendC::HardEvent::S_MTE3>();
    AscendC::DataCopyPad(gm, result, copy);
    TileXRGrouped::StateEvent<AscendC::HardEvent::MTE3_S>();
}

#elif PROBE_KIND == 2
#include "alltoall_jetty_peers_simt.h"

extern "C" __global__ __aicore__ void tilexr_sst_minidemo()
{
    using namespace TileXRJettyPeers;
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> buffer, args;
    pipe.InitBuffer(buffer, 2048U);
    pipe.InitBuffer(args, (sizeof(JettyBatchArgs) + 31U) & ~31U);
    auto wqes = buffer.Get<uint8_t>();
    auto data = reinterpret_cast<__ubuf__ JettyBatchArgs *>(args.Get<uint8_t>().GetPhyAddr());
    auto words = wqes.ReinterpretCast<uint32_t>();
    for (uint32_t i = 0U; i < 512U; ++i) {
        words.SetValue(i, 0xA5A5A5A5U);
    }
    data->peers[0].localBase = 0x100000000ULL;
    data->peers[0].remoteBase = 0x100002000ULL;
    data->peers[0].eidL = 0;
    data->peers[0].eidH = 0;
    data->peers[0].first = 0;
    data->peers[0].count = 32;
    data->peers[0].localToken = 0;
    data->peers[0].remoteToken = 0;
    data->peers[0].tokenValid = 0;
    data->peers[0].jettyType = 0;
    data->peers[0].hint = 0;
    data->peers[0].tpn = 0;
    data->peers[0].tid = 0;
    data->destinations = 1;
    data->phaseRound = 0;
    data->cycleWqes = 0;
    data->phaseIndex = 0;
    data->batchStart = 0;
    data->batchCount = 32;
    data->totalWqes = 32;
    data->curHead = 0;
    AscendC::PipeBarrier<PIPE_ALL>();
    AscendC::Simt::Dim3 threads {32U, 1U, 1U};
    AscendC::Simt::VF_CALL<BuildJettyPeersBatch<true>>(
        threads, reinterpret_cast<__ubuf__ uint8_t *>(wqes.GetPhyAddr()), data);
    TileXR::UDMASyncEvent<AscendC::HardEvent::V_MTE3>();
    AscendC::GlobalTensor<uint8_t> gm;
    gm.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t *>(ResultAddress), 2048U);
    AscendC::DataCopy(gm, wqes, 2048U);
    TileXR::UDMASyncEvent<AscendC::HardEvent::MTE3_S>();
}

#elif PROBE_KIND == 3
#include "tilexr/comm/sdma/device/api.h"
#include "alltoall_a5_queue_state.h"

extern "C" __global__ __aicore__ void tilexr_sst_minidemo()
{
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> scratch, report;
    pipe.InitBuffer(scratch, 64U);
    pipe.InitBuffer(report, 64U);
    auto args = reinterpret_cast<const __gm__ TileXR::CommArgs *>(0x2ff000000ULL);
    bool prewarm = TileXR::SDMAPrewarmSqPages(args, 16U, scratch.Get<uint8_t>());
    TileXRGrouped::StoreQueueState(reinterpret_cast<__gm__ uint32_t *>(ResultAddress),
                                   prewarm ? 0U : 7U, report.Get<uint32_t>());
}

#elif PROBE_KIND == 4 || PROBE_KIND == 5
#include "alltoall_a5_common.h"
#include "alltoall_a5_udma_mte.h"

extern "C" __global__ __aicore__ void tilexr_sst_minidemo(
    GM_ADDR commGM, GM_ADDR infoGM, GM_ADDR registryGM, GM_ADDR inputGM)
{
    using namespace TileXR;
    using namespace TileXRGrouped;
    const auto comm = reinterpret_cast<const __gm__ CommArgs *>(commGM);
    constexpr uint32_t sender = PROBE_KIND == 4 ? 1U : 0U;
    constexpr uint32_t peer = 1U - sender;
    if (comm->rank != sender) {
        return;
    }
    auto info = reinterpret_cast<__gm__ UDMAInfo *>(infoGM);
    const auto registry = reinterpret_cast<const __gm__ TileXRUDMAProfileRegistry *>(registryGM);
    const auto input = reinterpret_cast<const __gm__ uint8_t *>(inputGM);
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> wqe, read, write, output;
    pipe.InitBuffer(wqe, TILEXR_UDMA_WQE_SCRATCH_BYTES);
    pipe.InitBuffer(read, 64U);
    pipe.InitBuffer(write, 64U);
    pipe.InitBuffer(output, 32U);
    UDMAMteTransport transport(read.Get<uint32_t>(), write.Get<uint32_t>());
    const uint32_t qp = DirectQp(sender, peer, kDirectSharedQpCount);
    uint32_t frontier = 0;
    uint32_t flush = UINT32_MAX;
    uint32_t quiet = UINT32_MAX;
#if PROBE_KIND == 4
    const uint32_t post = transport.PostPayloadDeferred(comm, info, registry, wqe.Get<uint8_t>(),
        peer, qp, input, kWorkspaceRegion, kWorkspaceRegion, 516U, 516U,
        TILEXR_UDMA_SQE_FLAG_COMPLETION);
    if (post == TILEXR_UDMA_STATUS_SUCCESS) {
        flush = transport.Flush(info, peer, qp, frontier);
        if (flush == TILEXR_UDMA_STATUS_SUCCESS) {
            quiet = transport.QuietPublished(info, peer, qp, frontier);
        }
    }
#else
    uint32_t post = TILEXR_UDMA_STATUS_SUCCESS;
    const auto queue = UDMAGetWQCtx(info, peer, qp);
    const uint32_t sqByteOffset = queue->bufAddr & 511U;
    const uint32_t first = (512U - sqByteOffset) / 64U;
    for (uint32_t i = 0; i < 5U; ++i) {
        post = transport.PostRawDeferred(comm, info, registry, wqe.Get<uint8_t>(),
            peer, qp, input + 8U * i, kWorkspaceRegion, kWorkspaceRegion, 64U + 8U * i, 8U,
            TILEXR_UDMA_SQE_FLAG_COMPLETION);
        if (post != TILEXR_UDMA_STATUS_SUCCESS) break;
        if (i == 4U || (TILEXR_ALLTOALL_A5_SIM_SPLIT_SQ_FETCH && i + 1U == first)) {
            flush = transport.Flush(info, peer, qp, frontier);
            if (flush != TILEXR_UDMA_STATUS_SUCCESS) break;
            quiet = transport.QuietPublished(info, peer, qp, frontier);
            if (quiet != TILEXR_UDMA_STATUS_SUCCESS) break;
        }
    }
#endif
    auto result = output.Get<uint32_t>();
    result.SetValue(0, post);
    result.SetValue(1, flush);
    result.SetValue(2, quiet);
    result.SetValue(3, frontier);
    AscendC::GlobalTensor<uint32_t> gm;
    gm.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(sender * 0x2000000000ULL + ResultAddress), 8U);
#if PROBE_KIND == 5
    result.SetValue(4, sqByteOffset);
#endif
    const AscendC::DataCopyExtParams copy {1U, PROBE_KIND == 4 ? 16U : 20U, 0U, 0U, 0U};
    StateEvent<AscendC::HardEvent::S_MTE3>();
    AscendC::DataCopyPad(gm, result, copy);
    StateEvent<AscendC::HardEvent::MTE3_S>();
}
#endif
