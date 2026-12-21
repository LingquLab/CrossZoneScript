# Copyright (c) 2026 TileXR Project.
# 单变量带宽归因实验（基于已合入的 4213786c CQ 修复，全部隔离在 cq-exp-bw-* 目录，不覆盖原构建）：
# Group A（正式完整 copyout，8/8 字节级校验 PASS）：
#   bw0_base     : 4213786c 基线（停等排空 + 逐 WQE CQE + Credit + 完整 SDMA copyout）
#   bw1_pipe     : 单变量 #1 —— 发送侧 2-batch 流水（双 64B 通知源槽交替，不停等排空）
#   bw2_nocredit : 单变量 #2 —— bw1_pipe + 去除冗余 Credit IPC（依赖双平面因果顺序）
#   bw3_fastpost : 单变量 #3 —— bw2_nocredit + 批次级提交（每批仅尾包 1 CQE + 1 次 DSB_DDR）
#   外加最佳正式变体的 chunk/batch 尾块重叠扫描。
# Group B（独立无 copyout 端口压测诊断版，显式标注 DIAGNOSTIC_NO_COPYOUT，不触碰正式构建）：
#   bw4_nocopy   : 单变量 #4 —— bw2_nocredit + 去除 SDMA copyout 与 CopySelf（保留全量数据 + Ready）
#   覆盖 Pure Fullmesh [1,0,0]、Pure Clos [0,6,2]、Hybrid [7,6,2] 无采样基准 + 120 物理端点实采。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
from job447a_health import health
import base64, hashlib, re

FIX_REV = '4213786c41a6e6e0eaff5526f91432729d3e03f6'
API_SHA = 'b13d9f3b27f5394ab70d74986d0f79d6477d8449b996128ea06283ede8221f79'
KERN_SHA = '17a3ea8bb479e46c7b903e95483f12ecf5781bde536f08ccf0f49961a93227ff'
FIX_LINKED = '70c60b31bdbe4685'


def make_variants(kern_text):
    # 1) bw1_pipe: 2-batch pipelined send with 2 alternating 64B signal source slots (within 512B stride)
    old_send_loop = '''    const uint64_t sourceOffset = ctx.signalSourceOffset + uint64_t(core) * TileXRHybrid8::kSignalStride;
    auto signal = reinterpret_cast<__gm__ uint64_t *>(ctx.workspace + sourceOffset);
    uint64_t offset = part.begin; uint32_t chunks = 0U;
    while (offset < part.end) {
        for (uint32_t n = 0U; n < TileXRHybrid8::Batch(config) && offset < part.end; ++n) {
            const uint64_t bytes = part.end - offset < chunk ? part.end - offset : chunk;
            const uint32_t result = TileXR::UDMAProfilePutRawLocalNbiOnQpDeferred(
                ctx.comm, ctx.profileInfo, ctx.registry, wqe, peer, qp,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer + offset,
                kWorkspaceRegion, kWorkspaceRegion,
                ctx.payloadOffset[plane] + uint64_t(ctx.rank) * ctx.bytesPerPeer + offset,
                bytes, TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION);
            if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
            }
            offset += bytes; ++chunks;
        }
        // 只有上一批 quiet 完成后，才覆盖本核独占的通知源。
        *signal = TileXRFullmesh8::Progress(ctx.magic, chunks);
        TileXR::UDMACleanCacheLines(reinterpret_cast<__gm__ uint8_t *>(signal), sizeof(uint64_t));
        uint32_t result = TileXR::UDMAProfilePutNbiOnQpWithFlagDeferred(
            ctx.comm, ctx.profileInfo, ctx.registry, wqe, peer, qp,
            kWorkspaceRegion, sourceOffset, kWorkspaceRegion,
            ctx.signalOffset[plane] + TileXRHybrid8::SignalOffset(ctx.rank, lane), sizeof(uint64_t),
            TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION);
        if (result == TileXR::TILEXR_UDMA_STATUS_SUCCESS)
            result = TileXR::UDMAProfileFlushQpDoorbell(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
        }
        const uint32_t frontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, frontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            uint64_t detail = result;
#if defined(TILEXR_HYBRID8_CQ_SNAPSHOT) && TILEXR_HYBRID8_CQ_SNAPSHOT == 1
            if (result == TileXR::TILEXR_UDMA_STATUS_CQ_TIMEOUT) {
                detail = TimeoutSnapshot(ctx, peer, qp, frontier);
            }
#endif
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, detail);
            return false;
        }
    }'''
    assert old_send_loop in kern_text, 'old_send_loop not found'

    pipe_send_loop = '''    const uint64_t sourceOffset = ctx.signalSourceOffset + uint64_t(core) * TileXRHybrid8::kSignalStride;
    uint64_t offset = part.begin; uint32_t chunks = 0U;
    uint32_t prevFrontier = 0U; bool hasPending = false; uint32_t batchIdx = 0U;
    while (offset < part.end) {
        for (uint32_t n = 0U; n < TileXRHybrid8::Batch(config) && offset < part.end; ++n) {
            const uint64_t bytes = part.end - offset < chunk ? part.end - offset : chunk;
            const uint32_t result = TileXR::UDMAProfilePutRawLocalNbiOnQpDeferred(
                ctx.comm, ctx.profileInfo, ctx.registry, wqe, peer, qp,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer + offset,
                kWorkspaceRegion, kWorkspaceRegion,
                ctx.payloadOffset[plane] + uint64_t(ctx.rank) * ctx.bytesPerPeer + offset,
                bytes, TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION);
            if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
            }
            offset += bytes; ++chunks;
        }
        const uint64_t slotOffset = sourceOffset + uint64_t(batchIdx & 1U) * 64U;
        auto signal = reinterpret_cast<__gm__ uint64_t *>(ctx.workspace + slotOffset);
        *signal = TileXRFullmesh8::Progress(ctx.magic, chunks);
        TileXR::UDMACleanCacheLines(reinterpret_cast<__gm__ uint8_t *>(signal), sizeof(uint64_t));
        uint32_t result = TileXR::UDMAProfilePutNbiOnQpWithFlagDeferred(
            ctx.comm, ctx.profileInfo, ctx.registry, wqe, peer, qp,
            kWorkspaceRegion, slotOffset, kWorkspaceRegion,
            ctx.signalOffset[plane] + TileXRHybrid8::SignalOffset(ctx.rank, lane), sizeof(uint64_t),
            TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION);
        if (result == TileXR::TILEXR_UDMA_STATUS_SUCCESS)
            result = TileXR::UDMAProfileFlushQpDoorbell(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
        }
        const uint32_t curFrontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        if (hasPending) {
            result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
            if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
            }
        }
        prevFrontier = curFrontier;
        hasPending = true;
        ++batchIdx;
    }
    if (hasPending) {
        const uint32_t result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
        }
    }'''
    bw1_pipe = kern_text.replace(old_send_loop, pipe_send_loop, 1)

    # 2) bw2_nocredit: bw1_pipe minus redundant Credit IPC (proven safe by 2-plane causal dependency)
    old_credit_wait = '''    uint64_t observed = 0U;
    if (!ctx.firstInvocation && !WaitIpcToken(LocalIpc(ctx, peer, kCreditOffsetBytes),
            CreditToken(ctx.previousMagic, 1U), ctx.waitIterations, ipc, observed, ctx.status)) {
        RecordStatus(ctx.status, core, kStatusCreditTimeout, lane, peer, observed); return false;
    }'''
    old_credit_pub = '    PublishIpcToken(RemoteIpc(ctx, peer, kCreditOffsetBytes), CreditToken(ctx.magic, 1U), ipc);'
    assert old_credit_wait in bw1_pipe and old_credit_pub in bw1_pipe
    bw2_nocredit = bw1_pipe.replace(old_credit_wait, '    (void)ipc;', 1).replace(old_credit_pub, '    // no-credit dual-plane causal reuse', 1)

    # 3) bw3_fastpost: bw2_nocredit + 1 CQE per batch (payload sqeFlag=0, signal ORDERED_COMPLETION) + 1 DDR barrier per batch
    fastpost_send_loop = '''    const uint64_t sourceOffset = ctx.signalSourceOffset + uint64_t(core) * TileXRHybrid8::kSignalStride;
    auto sq = TileXR::UDMAGetWQCtx(ctx.profileInfo, peer, qp);
    auto rmtMem = TileXR::UDMAGetRemoteMemInfo(ctx.profileInfo, peer, qp);
    if (sq == nullptr || rmtMem == nullptr || rmtMem->eidAddr == 0U ||
        sq->bufAddr == 0U || sq->headAddr == 0U || sq->tailAddr == 0U ||
        sq->wqeCntAddr == 0U || sq->dbAddr == 0U || sq->depth != TileXR::TILEXR_UDMA_SQ_BB_COUNT) {
        RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, TileXR::TILEXR_UDMA_STATUS_INVALID); return false;
    }
    __ubuf__ uint8_t *wqeBytes = reinterpret_cast<__ubuf__ uint8_t *>(wqe.GetPhyAddr());
    uint32_t curHead = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->headAddr), 0);
    uint32_t wqeCnt = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->wqeCntAddr), 0);
    uint64_t offset = part.begin; uint32_t chunks = 0U;
    uint32_t prevFrontier = 0U; bool hasPending = false; uint32_t batchIdx = 0U;
    const uint32_t batchLimit = TileXRHybrid8::Batch(config);
    while (offset < part.end) {
        const uint32_t tail = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->tailAddr), 0);
        const uint32_t outstanding = curHead - tail;
        if (outstanding > sq->depth || batchLimit + 1U > sq->depth - outstanding) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, TileXR::TILEXR_UDMA_STATUS_SQ_FULL); return false;
        }
        for (uint32_t n = 0U; n < batchLimit && offset < part.end; ++n) {
            const uint64_t bytes = part.end - offset < chunk ? part.end - offset : chunk;
            __gm__ uint8_t *remoteAddr = TileXR::UDMAProfileRegisteredAddr(
                ctx.registry, peer, kWorkspaceRegion,
                ctx.payloadOffset[plane] + uint64_t(ctx.rank) * ctx.bytesPerPeer + offset);
            __gm__ uint8_t *localAddr = ctx.input + uint64_t(peer) * ctx.bytesPerPeer + offset;
            TileXR::UDMAClearWqeScratch(wqeBytes, TileXR::TILEXR_UDMA_WQE_BB_BYTES);
            TileXR::UDMAFillSqeCtx<TileXR::UDMAOpcode::WRITE>(
                reinterpret_cast<__ubuf__ TileXR::UDMASqeCtx *>(wqeBytes), remoteAddr, rmtMem, curHead, 0U);
            TileXR::UDMAFillSgeCtx(
                reinterpret_cast<__ubuf__ TileXR::UDMASgeCtx *>(wqeBytes + sizeof(TileXR::UDMASqeCtx)),
                bytes, localAddr, sq->localTokenId);
            TileXR::UDMAPublishWqe(wqe, sq, curHead, 1U);
            curHead += 1U;
            offset += bytes; ++chunks;
        }
        const uint64_t slotOffset = sourceOffset + uint64_t(batchIdx & 1U) * 64U;
        auto signal = reinterpret_cast<__gm__ uint64_t *>(ctx.workspace + slotOffset);
        *signal = TileXRFullmesh8::Progress(ctx.magic, chunks);
        TileXR::UDMACleanCacheLines(reinterpret_cast<__gm__ uint8_t *>(signal), sizeof(uint64_t));
        __gm__ uint8_t *remoteSig = TileXR::UDMAProfileRegisteredAddr(
            ctx.registry, peer, kWorkspaceRegion,
            ctx.signalOffset[plane] + TileXRHybrid8::SignalOffset(ctx.rank, lane));
        __gm__ uint8_t *localSig = TileXR::UDMAProfileRegisteredAddr(
            ctx.registry, ctx.rank, kWorkspaceRegion, slotOffset);
        TileXR::UDMAClearWqeScratch(wqeBytes, TileXR::TILEXR_UDMA_WQE_BB_BYTES);
        TileXR::UDMAFillSqeCtx<TileXR::UDMAOpcode::WRITE>(
            reinterpret_cast<__ubuf__ TileXR::UDMASqeCtx *>(wqeBytes),
            remoteSig, rmtMem, curHead, TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION);
        TileXR::UDMAFillSgeCtx(
            reinterpret_cast<__ubuf__ TileXR::UDMASgeCtx *>(wqeBytes + sizeof(TileXR::UDMASqeCtx)),
            sizeof(uint64_t), localSig, sq->localTokenId);
        TileXR::UDMAPublishWqe(wqe, sq, curHead, 1U);
        curHead += 1U;
        wqeCnt += 1U;
        st_dev(curHead, reinterpret_cast<__gm__ uint32_t *>(sq->headAddr), 0);
        st_dev(wqeCnt, reinterpret_cast<__gm__ uint32_t *>(sq->wqeCntAddr), 0);
        TileXR::UDMAMemoryBarrier();
        st_dev(curHead, reinterpret_cast<__gm__ uint32_t *>(sq->dbAddr), 0);
        const uint32_t curFrontier = curHead;
        if (hasPending) {
            const uint32_t result = TileXR::UDMAProfileQuietStatusOnQpUntil(
                ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
            if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
            }
        }
        prevFrontier = curFrontier;
        hasPending = true;
        ++batchIdx;
    }
    if (hasPending) {
        const uint32_t result = TileXR::UDMAProfileQuietStatusOnQpUntil(
            ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
        }
    }'''
    bw3_fastpost = bw2_nocredit.replace(pipe_send_loop, fastpost_send_loop, 1)

    # 4) bw4_nocopy: DIAGNOSTIC ONLY - bw2_nocredit minus SDMA copyout & CopySelf (still waits for all Ready tokens!)
    old_recv = bw2_nocredit[bw2_nocredit.index('__aicore__ inline bool Receive('):bw2_nocredit.index('} // namespace')]
    nocopy_recv = '''__aicore__ inline bool Receive(const KernelContext &ctx, uint32_t core, uint32_t config,
    AscendC::LocalTensor<uint8_t> ipc)
{
    const uint32_t peer = core - TileXRHybrid8::kSendCores;
    if (peer == ctx.rank) return true;
    TileXRHybrid8::Segment parts[TileXRHybrid8::kLanes];
    uint32_t needChunks[TileXRHybrid8::kLanes] = {};
    bool done[TileXRHybrid8::kLanes] = {};
    uint32_t remainingLanes = 0U;
    const uint32_t chunk = TileXRHybrid8::ChunkBytes(config);
    for (uint32_t lane = 0U; lane < TileXRHybrid8::kLanes; ++lane) {
        parts[lane] = TileXRHybrid8::Split(ctx.bytesPerPeer / 4U, TileXRHybrid8::FullmeshWeight(config),
            ctx.primaryWeight, ctx.secondaryWeight, lane);
        const uint64_t bytes = parts[lane].end - parts[lane].begin;
        if (bytes == 0U) {
            done[lane] = true;
        } else {
            needChunks[lane] = static_cast<uint32_t>((bytes - 1U) / chunk + 1U);
            ++remainingLanes;
        }
    }
    uint64_t idle = 0U;
    while (remainingLanes > 0U && idle < ctx.waitIterations) {
        bool progressed = false;
        for (uint32_t lane = 0U; lane < TileXRHybrid8::kLanes; ++lane) {
            if (done[lane]) continue;
            auto readyAddress = reinterpret_cast<__gm__ uint64_t *>(ctx.workspace +
                ctx.signalOffset[ActivePlane(ctx)] + TileXRHybrid8::SignalOffset(peer, lane));
            const uint64_t ready = LoadReadyToken(readyAddress, ipc);
            const uint32_t available = static_cast<uint32_t>(ready);
            if ((ready >> 32U) != uint64_t(ctx.magic) || available == 0U) continue;
            if (available > needChunks[lane]) {
                RecordStatus(ctx.status, core, kStatusInvalid, lane, peer, ready); return false;
            }
            if (available == needChunks[lane]) {
                done[lane] = true;
                --remainingLanes;
                progressed = true;
            }
        }
        idle = progressed ? 0U : idle + 1U;
        if (!progressed && (idle & 1023U) == 0U && LoadIpcToken(ctx.status, ipc) != 0U) return false;
    }
    if (remainingLanes > 0U) {
        RecordStatus(ctx.status, core, kStatusReadyTimeout, 0U, peer, remainingLanes); return false;
    }
    return true;
}
'''
    bw4_nocopy = bw2_nocredit.replace(old_recv, nocopy_recv, 1)
    return {
        'bw1_pipe': ('cq-exp-bw1-pipe', bw1_pipe),
        'bw2_nocredit': ('cq-exp-bw2-nocredit', bw2_nocredit),
        'bw3_fastpost': ('cq-exp-bw3-fastpost', bw3_fastpost),
        'bw4_nocopy': ('cq-exp-bw4-nocopy', bw4_nocopy),
    }


DIAG_DRIVER_CPP = r'''#include <acl/acl.h>
#include <tilexr/collectives.h>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>

static void Check(int status, const char *step) {
    if (status != 0) throw std::runtime_error(std::string(step) + ": " + std::to_string(status));
}
static uint64_t Number(const char *text) {
    char *end = nullptr; errno = 0;
    auto v = std::strtoull(text, &end, 10);
    if (errno || !end || *end) throw std::runtime_error("invalid num");
    return v;
}
int main(int argc, char **argv) {
    int rank = -1;
    try {
        if (argc != 5) return 2;
        rank = static_cast<int>(Number(argv[1]));
        const uint64_t peerBytes = Number(argv[2]);
        const uint64_t warmup = Number(argv[3]);
        const uint64_t iterations = Number(argv[4]);
        const size_t total = static_cast<size_t>(peerBytes * 8U);
        const size_t perPeer = static_cast<size_t>(peerBytes / sizeof(uint32_t));
        Check(aclInit(nullptr), "aclInit");
        Check(aclrtSetDevice(rank), "aclrtSetDevice");
        aclrtStream stream = nullptr;
        Check(aclrtCreateStream(&stream), "aclrtCreateStream");
        TileXRCommPtr comm = nullptr;
        Check(TileXRCommInitRankWithSharedQpDomain(0, 8, rank, &comm), "comm init");
        void *input = nullptr, *output = nullptr;
        Check(aclrtMalloc(&input, total, ACL_MEM_MALLOC_HUGE_FIRST), "input malloc");
        Check(aclrtMalloc(&output, total, ACL_MEM_MALLOC_HUGE_FIRST), "output malloc");
        Check(aclrtMemset(input, total, 0x5a, total), "input init");
        Check(aclrtMemset(output, total, 0xa5, total), "output init");
        auto launch = [&] {
            Check(TileXRAllToAllFullmeshClos8(input, output, static_cast<int64_t>(perPeer),
                TileXR::TILEXR_DATA_TYPE_INT32, comm, stream), "launch");
        };
        auto checkStatus = [&] {
            TileXRAllToAllStatus st {};
            int ret = TileXRAllToAllCheckStatus(comm, stream, &st);
            if (ret != 0) {
                throw std::runtime_error("device status ret=" + std::to_string(ret) +
                    " code=" + std::to_string(st.code) + " core=" + std::to_string(st.core) +
                    " group=" + std::to_string(st.group) + " peer=" + std::to_string(st.peer) +
                    " detail=" + std::to_string(st.detail));
            }
        };
        for (uint64_t i = 0; i < warmup; ++i) launch();
        checkStatus();
        aclrtEvent begin = nullptr, end = nullptr;
        Check(aclrtCreateEvent(&begin), "begin");
        Check(aclrtCreateEvent(&end), "end");
        std::cout << "{\"rank\":" << rank << ",\"batch\":0,\"phase\":\"timed_begin\"}" << std::endl;
        Check(aclrtRecordEvent(begin, stream), "record begin");
        for (uint64_t i = 0; i < iterations; ++i) launch();
        Check(aclrtRecordEvent(end, stream), "record end");
        Check(aclrtSynchronizeStream(stream), "sync");
        std::cout << "{\"rank\":" << rank << ",\"batch\":0,\"phase\":\"timed_end\"}" << std::endl;
        float ms = 0.0F;
        Check(aclrtEventElapsedTime(&ms, begin, end), "elapsed");
        checkStatus();
        const double us = double(ms) * 1000.0 / double(iterations);
        std::cout << "{\"mode\":\"DIAGNOSTIC_NO_COPYOUT\",\"rank\":" << rank
                  << ",\"peer_bytes\":" << peerBytes << ",\"iterations\":" << iterations
                  << ",\"mean_us\":" << us << ",\"remote_payload_GBps\":"
                  << double(peerBytes) * 7.0 / (us * 1000.0)
                  << ",\"alg_GBps\":" << double(peerBytes) * 8.0 / (us * 1000.0)
                  << ",\"full_copyout\":false,\"check\":\"SKIPPED_DIAGNOSTIC\"}" << std::endl;
        Check(aclrtDestroyEvent(begin), "db"); Check(aclrtDestroyEvent(end), "de");
        Check(aclrtFree(input), "fi"); Check(aclrtFree(output), "fo");
        Check(TileXRCommDestroy(comm), "cd"); Check(aclrtDestroyStream(stream), "ds");
        Check(aclrtResetDevice(rank), "rd"); Check(aclFinalize(), "fin");
        return 0;
    } catch (const std::exception &e) {
        std::cerr << "rank=" << rank << " FAIL " << e.what() << std::endl;
        std::_Exit(1);
    }
}
'''


if __name__ == '__main__':
    repo = local / 'candidate-bw'
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'fetch', '-q', '--depth=1',
                    'https://github.com/LingquLab/TileXR.git', FIX_REV],
                   check=True, timeout=120, capture_output=True)
    api_bytes = subprocess.check_output(['git', '-C', str(repo), 'show', FIX_REV + ':include/tilexr/comm/udma/device/api.h'])
    kern_bytes = subprocess.check_output(['git', '-C', str(repo), 'show', FIX_REV + ':src/collectives/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'])
    assert hashlib.sha256(api_bytes).hexdigest() == API_SHA
    assert hashlib.sha256(kern_bytes).hexdigest() == KERN_SHA

    variants = make_variants(kern_bytes.decode('utf-8'))
    spec_payload = json.dumps({
        'api_b64': base64.b64encode(api_bytes).decode(),
        'diag_cpp_b64': base64.b64encode(DIAG_DRIVER_CPP.encode()).decode(),
        'variants': [
            {'name': name, 'vdir': vdir, 'kern_b64': base64.b64encode(src.encode()).decode()}
            for name, (vdir, src) in variants.items()
        ],
    })

    BUILD_REMOTE = r'''import base64, hashlib, json, os, shutil, socket, struct, subprocess, tarfile, tempfile
from pathlib import Path

assert socket.gethostname() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
archive = base / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == 'a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195'
lib = base / 'build/src/collectives/libtilexr-collectives.so'
assert hashlib.sha256(lib.read_bytes()).hexdigest() == '4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'

spec = json.loads(base64.b64decode('SPEC_B64').decode())
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2', str(cann)
linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

fix_obj = base / 'cq-exp-fix-4213786c/tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
fix_linked = hashlib.sha256(fix_obj.read_bytes()).hexdigest()
rows = [{'name': 'bw0_base', 'vdir': 'cq-exp-fix-4213786c', 'linked': fix_linked, 'digest': 'reused_4213786c'}]

with tempfile.TemporaryDirectory() as d:
    src = Path(d)
    with tarfile.open(archive) as tar:
        for m in tar:
            if not m.isfile() or not m.name.startswith(('include/', 'src/collectives/kernels/', '3rdparty/')):
                continue
            assert '..' not in Path(m.name).parts
            tar.extract(m, d)
    k = src / 'src/collectives/kernels'
    kfile = k / 'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'
    afile = src / 'include/tilexr/comm/udma/device/api.h'
    afile.write_bytes(base64.b64decode(spec['api_b64']))
    opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src/'3rdparty', src/'include', k]]
    for item in spec['variants']:
        path = base / item['vdir']
        obj = path / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
        if not obj.is_file():
            kfile.write_bytes(base64.b64decode(item['kern_b64']))
            cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(kfile), '-o', 'hy.o']
            r = subprocess.run(cmd, cwd=d, text=True, capture_output=True, timeout=120)
            if r.returncode:
                raise RuntimeError(item['name'] + ': ' + ' | '.join([x[:180] for x in r.stderr.splitlines() if 'error:' in x][:3] or [r.stderr[-300:]]))
            data = (src / 'hy.o').read_bytes()
            assert data[:6] == bytes([127, 69, 76, 70, 2, 1])
            offset = struct.unpack_from('<Q', data, 40)[0]
            stride, count = struct.unpack_from('<HH', data, 58)
            sections = []
            for i in range(count):
                _, kind, flags, _, pos, size = struct.unpack_from('<IIQQQQ', data, offset + i * stride)
                if kind == 1 and (flags & 4) and size:
                    sections.append(data[pos:pos + size])
            digest = hashlib.sha256(b''.join(sections)).hexdigest()
            (path / 'tilexr/kernels').mkdir(parents=True, exist_ok=True)
            shutil.copyfile(lib, path / lib.name)
            subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', 'hy.o', '--static', '--allow-multiple-definition', '-o', str(obj)], cwd=d, check=True, timeout=30)
            linked = hashlib.sha256(obj.read_bytes()).hexdigest()
        else:
            digest = 'reused'
            linked = hashlib.sha256(obj.read_bytes()).hexdigest()
        rows.append({'name': item['name'], 'vdir': item['vdir'], 'digest': digest[:16], 'linked': linked})

    # Build isolated diagnostic no-copyout driver inside cq-exp-bw4-nocopy/diag_port_burn
    nocopy_dir = base / 'cq-exp-bw4-nocopy'
    diag_bin = nocopy_dir / 'diag_port_burn'
    if not diag_bin.is_file():
        diag_cpp = src / 'diag_port_burn.cpp'
        diag_cpp.write_bytes(base64.b64decode(spec['diag_cpp_b64']))
        rpaths = ':'.join([
            str(nocopy_dir),
            str(base / 'build/src/comm'),
            str(base / 'build/src/diagnostics'),
            str(cann / 'lib64'),
            str(cann / 'aarch64-linux/lib64'),
            '/usr/local/Ascend/driver/lib64/driver',
            '/usr/local/Ascend/driver/lib64/common',
        ])
        gxx = [
            'g++', '-std=c++14', '-O2', str(diag_cpp),
            '-I' + str(src / 'include'),
            '-I' + str(cann / 'aarch64-linux/include'),
            '-L' + str(nocopy_dir),
            '-L' + str(base / 'build/src/comm'),
            '-L' + str(base / 'build/src/diagnostics'),
            '-L' + str(cann / 'lib64'),
            '-L' + str(cann / 'aarch64-linux/lib64'),
            '-L/usr/local/Ascend/driver/lib64/driver',
            '-L/usr/local/Ascend/driver/lib64/common',
            '-Wl,-rpath,' + rpaths,
            '-Wl,-rpath-link,' + rpaths,
            '-ltilexr-collectives', '-ltile-comm', '-lascendcl',
            '-o', str(diag_bin),
        ]
        gr = subprocess.run(gxx, capture_output=True, text=True, timeout=120)
        assert gr.returncode == 0, 'diag_port_burn compile failed: ' + gr.stderr[-500:]
    diag_sha = hashlib.sha256(diag_bin.read_bytes()).hexdigest()[:16]
print(json.dumps({'stage': 'bw_build', 'rows': rows, 'diag_bin_sha': diag_sha}))
'''

    r = subprocess.run(ssh + ['python3 -'], input=BUILD_REMOTE.replace('SPEC_B64', base64.b64encode(spec_payload.encode()).decode()),
                       capture_output=True, text=True, timeout=400)
    assert r.returncode == 0, r.stderr[-600:]
    binfo = json.loads(r.stdout.splitlines()[-1])
    assert binfo['stage'] == 'bw_build'
    vmap = {row['name']: row for row in binfo['rows']}
    print(json.dumps({'stage': 'bw_build', 'variants': {k: {'vdir': v['vdir'], 'linked': v['linked'][:16]} for k, v in vmap.items()}, 'diag_bin_sha': binfo['diag_bin_sha']}), flush=True)

    before = health()

    def run_formal(tag, vname, weights, chunk_kib, batch, iters=400):
        info = vmap[vname]
        v, rc = call(tag, dict(
            action='run_smoke',
            operator_mode='hybrid',
            weights=weights,
            variant_dir=info['vdir'],
            linked=info['linked'],
            watch_occupancy=False,
            peer_bytes=134217728,
            checks=8,
            warmup=10,
            iterations=iters,
            batches=1,
            run_seconds=180,
            chunk_kib=chunk_kib,
            payload_batch=batch,
            require_device_status=True,
            timeout=260,
        ))
        if not v or 'ranks' not in v:
            raise RuntimeError(tag + ': ' + (str(v)[:400] if v else 'No structured result'))
        assert v['revision'] == revision and len(v['ranks']) == 8
        rates = [round(y['remote_payload_GBps'], 2) for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
        us_vals = [round(y['mean_us'], 1) for x in v['ranks'] for y in x['records'] if 'mean_us' in y]
        row = dict(
            stage='formal',
            case=tag,
            variant=vname,
            weights=weights,
            chunk=chunk_kib,
            batch=batch,
            iters=iters,
            status=v['status'],
            val=sum(x['validated'] for x in v['ranks']),
            us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
            rem_min=min(rates) if rates else None,
            rem_max=max(rates) if rates else None,
            err=re.findall(r'rank=\d+ FAIL [a-z0-9= _-]+', json.dumps(v['errors']))[:2],
        )
        print(json.dumps(row), flush=True)
        state, rc2 = call(tag + '-after', dict(action='inspect_device_availability', timeout=45))
        assert not rc2 and state['idle_device_count'] == 8 and not state['processes']
        return row

    # Group A1: Single-variable ablation on Pure Fullmesh [1,0,0] (chunk=2048, batch=8)
    run_formal('j447-cqx7-fm-base-b8', 'bw0_base', [1, 0, 0], 2048, 8, 400)
    run_formal('j447-cqx7-fm-pipe-b8', 'bw1_pipe', [1, 0, 0], 2048, 8, 400)
    r_nc = run_formal('j447-cqx7-fm-nc-b8', 'bw2_nocredit', [1, 0, 0], 2048, 8, 400)
    r_fp = run_formal('j447-cqx7-fm-fp-b8', 'bw3_fastpost', [1, 0, 0], 2048, 8, 400)

    best_formal = 'bw3_fastpost' if (r_fp['status'] == 'PASS' and r_fp['val'] == 8 and (r_fp['rem_min'] or 0) >= (r_nc['rem_min'] or 0)) else 'bw2_nocredit'

    # Group A2: Tail SDMA copyout overlap sweep on Pure Fullmesh [1,0,0] (all full copyout + 8/8 validated)
    for tag, ck, bt in [
        ('j447-cqx7-fm-best-2m-b2', 2048, 2),
        ('j447-cqx7-fm-best-2m-b1', 2048, 1),
        ('j447-cqx7-fm-best-1m-b2', 1024, 2),
    ]:
        run_formal(tag, best_formal, [1, 0, 0], ck, bt, 400)

    # Group A3: Single-variable impact on Pure Clos [0,6,2] and Hybrid [7,6,2] (full copyout + 8/8 validated)
    run_formal('j447-cqx7-cl-base-b4', 'bw0_base', [0, 6, 2], 2048, 4, 400)
    run_formal('j447-cqx7-cl-best-b4', best_formal, [0, 6, 2], 2048, 4, 400)
    run_formal('j447-cqx7-cl-best-b2', best_formal, [0, 6, 2], 2048, 2, 400)
    run_formal('j447-cqx7-hy-best-b4', best_formal, [7, 6, 2], 2048, 4, 400)
    run_formal('j447-cqx7-hy-best-b2', best_formal, [7, 6, 2], 2048, 2, 400)

    # Group B: Isolated DIAGNOSTIC_NO_COPYOUT port-burn runs + 120-port physical TX/RX sampling
    DIAG_RUN_REMOTE = r'''import concurrent.futures, hashlib, json, os, platform, re, signal, socket, subprocess, time
from pathlib import Path

assert platform.node() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
vdir = base / 'cq-exp-bw4-nocopy'
binary = vdir / 'diag_port_burn'
lib = vdir / 'libtilexr-collectives.so'
obj = vdir / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
assert binary.is_file() and lib.is_file() and obj.is_file()
assert hashlib.sha256(obj.read_bytes()).hexdigest() == 'NOCOPY_LINKED'

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not idle'

# Parse all 120 physical endpoints from /etc/hccl_rootinfo.json
rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rank in rootinfo['rank_list']:
    dev = int(rank['device_id'])
    for level in rank['level_list']:
        layer, kind = int(level['net_layer']), level['net_type']
        if not (layer == 0 and kind == 'TOPO_FILE_DESC' or layer == 1 and kind == 'CLOS'):
            continue
        for addr in level['rank_addr_list']:
            if addr.get('addr_type') != 'EID':
                continue
            names = addr['ports']
            role = 'fullmesh' if layer == 0 else 'clos' + str(len(names))
            for name in names:
                u, p = map(int, name.split('/'))
                ports.append(dict(device=dev, udie=u, port=p, role=role))
assert len(ports) == 120

def sample_ports_now(active_fn):
    def one(pt):
        b = active_fn()
        res = subprocess.run(
            ['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
             '-i', str(pt['device']), '-u', str(pt['udie']), '-p', str(pt['port']), '-time', '1000'],
            capture_output=True, text=True, timeout=15
        )
        a = active_fn()
        vals = dict(re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9]+(?:\.[0-9]+)?)\s+MB/sec', res.stdout))
        if res.returncode != 0 or set(vals) != {'TX', 'RX'}:
            return None
        return dict(**pt, active=(b and a), TX=float(vals['TX']), RX=float(vals['RX']))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        return [x for x in pool.map(one, ports) if x]

def summarize_groups(samples):
    active = [x for x in samples if x['active']]
    out = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in active if x['role'] == role]
        if not sub:
            continue
        by_dev = {}
        for x in sub:
            by_dev.setdefault(x['device'], []).append(x)
        dev_tx = [sum(p['TX'] for p in r) for r in by_dev.values()]
        out.append(dict(
            role=role, n=len(sub),
            gt100=sum(1 for x in sub if x['TX'] > 100.0 or x['RX'] > 100.0),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            rx=[round(min(x['RX'] for x in sub), 1), round(sum(x['RX'] for x in sub) / len(sub), 1), round(max(x['RX'] for x in sub), 1)],
            card_tx=[round(min(dev_tx), 1), round(sum(dev_tx) / len(dev_tx), 1), round(max(dev_tx), 1)],
        ))
    return len(active), out

def run_diag(tag, weights, chunk_kib, batch, iters, sample_ports=False):
    assert_idle()
    rdir = vdir / ('run-' + tag)
    rdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    libs = [vdir, base / 'build/src/comm', base / 'build/src/diagnostics',
            cann / 'lib64', cann / 'aarch64-linux/lib64',
            Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH'] = ':'.join(str(p) for p in libs) + ':' + env.get('LD_LIBRARY_PATH', '')
    env['LD_PRELOAD'] = str(lib)
    probe = subprocess.run(['/lib/ld-linux-aarch64.so.1', '--list', str(binary)], env=env, text=True, capture_output=True, timeout=15)
    matches = [ln.strip().split(' (')[0].split('=>')[-1].strip() for ln in probe.stdout.splitlines() if 'libtilexr-collectives.so' in ln]
    assert probe.returncode == 0 and matches == [str(lib)], (probe.returncode, matches)
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_KERNEL_VARIANT='urma_fullmesh_clos8',
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
        TILEXR_HYBRID8_CHUNK_KIB=str(chunk_kib), TILEXR_HYBRID8_BATCH=str(batch),
        TILEXR_HYBRID8_FULLMESH_WEIGHT=str(weights[0]),
        TILEXR_HYBRID8_CLOS6_WEIGHT=str(weights[1]),
        TILEXR_HYBRID8_CLOS2_WEIGHT=str(weights[2]),
        TILEXR_HYBRID8_WAIT_ITERATIONS='100000000',
        ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',
        ASCEND_GLOBAL_LOG_LEVEL='3',
        ASCEND_PROCESS_LOG_PATH=str(rdir / 'plog'),
    )
    procs, handles = [], []
    for rk in range(8):
        f = (rdir / f'rank{rk}.log').open('w'); handles.append(f)
        procs.append(subprocess.Popen([str(binary), str(rk), '134217728', '10', str(iters)], env=env, stdout=f, stderr=subprocess.STDOUT))

    def window_state():
        begun, ended = [], []
        for rk in range(8):
            txt = (rdir / f'rank{rk}.log').read_text(errors='replace')
            begun.append('"timed_begin"' in txt)
            ended.append('"timed_end"' in txt)
        return all(begun), any(ended)

    samples = []
    if sample_ports:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 40:
            if any(p.poll() is not None for p in procs):
                break
            b, e = window_state()
            if b and not e:
                time.sleep(0.5)
                samples = sample_ports_now(lambda: window_state() == (True, False))
                break
            time.sleep(0.2)
    t_wait = time.monotonic()
    rcs = []
    for p in procs:
        rem = max(5, 240 - (time.monotonic() - t_wait))
        try:
            rcs.append(p.wait(timeout=rem))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None:
                    q.kill()
            rcs.append(-9)
    for f in handles:
        f.close()
    if samples:
        (rdir / 'port-samples.json').write_text(json.dumps(samples, indent=2), encoding='utf-8')
    recs, errs = [], []
    for rk in range(8):
        for ln in (rdir / f'rank{rk}.log').read_text(errors='replace').splitlines():
            if 'FAIL' in ln and len(errs) < 2:
                errs.append(ln[:140])
            try:
                o = json.loads(ln)
                if isinstance(o, dict) and o.get('mode') == 'DIAGNOSTIC_NO_COPYOUT':
                    recs.append(o)
            except Exception:
                pass
    active_n, groups = summarize_groups(samples) if samples else (0, [])
    rates = [round(o['remote_payload_GBps'], 2) for o in recs]
    us_vals = [round(o['mean_us'], 1) for o in recs]
    print(json.dumps(dict(
        stage='diag_nocopy',
        case=tag, weights=weights, chunk=chunk_kib, batch=batch, iters=iters,
        ok=(all(rc == 0 for rc in rcs) and len(recs) == 8),
        us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
        rem_min=min(rates) if rates else None, rem_max=max(rates) if rates else None,
        active=active_n, groups=groups, err=errs,
    )), flush=True)
    assert_idle()

# Unsampled 400-iter ceiling checks across all 3 topologies
run_diag('fm-2m-b8', [1, 0, 0], 2048, 8, 400, False)
run_diag('fm-4m-b16', [1, 0, 0], 4096, 16, 400, False)
run_diag('cl-2m-b4', [0, 6, 2], 2048, 4, 400, False)
run_diag('cl-4m-b8', [0, 6, 2], 4096, 8, 400, False)
run_diag('hy-2m-b4', [7, 6, 2], 2048, 4, 400, False)
run_diag('hy-4m-b8', [7, 6, 2], 4096, 8, 400, False)

# Sustained 120-endpoint physical port sampling on all 3 topologies (~22-30s transfer windows)
run_diag('fm-ports', [1, 0, 0], 4096, 16, 9000, True)
run_diag('cl-ports', [0, 6, 2], 4096, 8, 10000, True)
run_diag('hy-ports', [7, 6, 2], 4096, 8, 16000, True)
'''

    dr = subprocess.run(ssh + ['python3 -'],
                        input=DIAG_RUN_REMOTE.replace('NOCOPY_LINKED', vmap['bw4_nocopy']['linked']),
                        capture_output=True, text=True, timeout=900)
    (local / 'bw-ablation-diag-stdout.log').write_text(dr.stdout, encoding='utf-8')
    (local / 'bw-ablation-diag-stderr.log').write_text(dr.stderr, encoding='utf-8')
    for line in dr.stdout.splitlines():
        try:
            o = json.loads(line)
            if isinstance(o, dict) and o.get('stage') == 'diag_nocopy':
                print(json.dumps(o), flush=True)
        except Exception:
            pass
    if dr.returncode != 0:
        raise RuntimeError('diag_nocopy failed: ' + dr.stderr[-500:])

    after = health()
    both = before.keys() & after.keys()
    print(json.dumps(dict(
        stage='link_counters',
        matched=len(both),
        missing=120 - len(both),
        changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
    )), flush=True)
