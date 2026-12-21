# Copyright (c) 2026 TileXR Project.
# 在第二台 8P 主机（作业 5ad4b6f3，端口 30151）隔离目录 zc-probe 下执行两项验证：
# 1) 同环境 HCCL alltoall_test AI_CPU 对照（1 GiB/rank，-c 1 + 120 端口物理实采）；
# 2) Formal Zero-Copy Direct-PUT 原型（URMA 直写已注册 output + enter IPC 屏障 + 重叠 CopySelf
#    + 每批聚合 CQE + 8/8 完整输出字节级校验 + 三路完成耗时偏斜统计 + 120 端口实采）。
import base64, hashlib, json, subprocess
from pathlib import Path

JOB_ID = '5ad4b6f3-7694-4c40-84f1-55959309c9fe'
SSH_PORT = 30151
KEY = Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert KEY.is_file()
SSH = [
    'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
    '-i', str(KEY), '-p', str(SSH_PORT),
    'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',
]
local = Path('D:/work/TileXR-results') / JOB_ID / 'zc-probe-1'
local.mkdir(parents=True, exist_ok=True)

ZC_KERNEL_CPP = r'''/* Copyright (c) 2026 TileXR Project.
 * 隔离验证 8P Zero-Copy Direct-PUT（URMA 直写远端已注册 output + enter IPC 防覆盖 + 重叠 CopySelf）。
 */
#include <cstdint>
#include "alltoall_a5_common.h"
#include "alltoall_fullmesh8_config.h"
#include "alltoall_hybrid8_config.h"
#include "kernel_operator.h"
#include <tilexr/comm/sdma/device/api.h>
#include <tilexr/comm/udma/device/api.h>

namespace {
constexpr uint32_t kIpcTransferBytes = 64U;
constexpr uint32_t kIpcBufferBytes = 512U;
constexpr uint32_t kEnterOffsetBytes = 64U;
constexpr uint32_t kLaneReadyBaseOffset = 192U;
constexpr uint32_t kLaneReadyStride = 64U;
static_assert(kLaneReadyBaseOffset + TileXRHybrid8::kLanes * kLaneReadyStride <= TileXR::CREDIT_IPC_STRIDE,
    "IPC lane ready slots exceed CREDIT_IPC_STRIDE");

using namespace TileXRGrouped;

struct ZcArgs {
    const __gm__ TileXR::CommArgs *comm;
    __gm__ TileXR::UDMAInfo *profileInfo;
    const __gm__ TileXR::TileXRUDMAProfileRegistry *registry;
    __gm__ uint8_t *input;
    __gm__ uint8_t *output;
    __gm__ uint64_t *status;
    __gm__ uint64_t *routeCycles;
    uint64_t bytesPerPeer;
    uint64_t waitIterations;
    int64_t magic;
    uint32_t rank;
    uint32_t primaryWeight;
    uint32_t secondaryWeight;
    uint32_t config;
    uint32_t firstInvocation;
};

__aicore__ inline void RecordStatus(__gm__ uint64_t *status,
    uint32_t core, uint32_t code, uint32_t group, int32_t peer, uint64_t detail)
{
    if (status == nullptr || code == kStatusSuccess) return;
    auto firstCode = reinterpret_cast<__gm__ uint32_t *>(status);
    if (AscendC::AtomicCas<uint32_t>(firstCode, 0U, code) != 0U) return;
    dsb(DSB_DDR);
    status[0] = code; status[1] = core; status[2] = group;
    status[3] = static_cast<uint32_t>(peer); status[4] = detail;
    pipe_barrier(PIPE_ALL);
    TileXR::UDMACleanCacheLines(reinterpret_cast<__gm__ uint8_t *>(status), kIpcTransferBytes);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}

__aicore__ inline uint64_t LoadIpcToken(__gm__ uint64_t *address, AscendC::LocalTensor<uint8_t> local)
{
    AscendC::GlobalTensor<uint8_t> global;
    global.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t *>(address), kIpcTransferBytes);
    const AscendC::DataCopyExtParams copy {1U, kIpcTransferBytes, 0U, 0U, 0U};
    const AscendC::DataCopyPadExtParams<uint8_t> pad {false, 0U, 0U, 0U};
    AscendC::DataCopyPad(local, global, copy, pad);
    AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
    return local.ReinterpretCast<uint64_t>().GetValue(0U);
}

__aicore__ inline void PublishIpcToken(__gm__ uint64_t *address, uint64_t token, AscendC::LocalTensor<uint8_t> local)
{
    local.ReinterpretCast<uint64_t>().SetValue(0U, token);
    AscendC::GlobalTensor<uint8_t> global;
    global.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t *>(address), kIpcTransferBytes);
    const AscendC::DataCopyExtParams copy {1U, kIpcTransferBytes, 0U, 0U, 0U};
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::DataCopyPad(global, local, copy);
    AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
}

__aicore__ inline bool WaitIpcToken(__gm__ uint64_t *address, uint64_t expected, uint64_t waitIterations,
    AscendC::LocalTensor<uint8_t> local, uint64_t &observed, __gm__ uint64_t *status)
{
    observed = 0U;
    for (uint64_t i = 0U; i < waitIterations; ++i) {
        observed = LoadIpcToken(address, local);
        if (observed >= expected) return true;
        if ((i & 1023U) == 0U && LoadIpcToken(status, local) != 0U) return false;
    }
    return false;
}

__aicore__ inline __gm__ uint64_t *LocalIpc(const ZcArgs &ctx, uint32_t peer, uint32_t fieldOffset)
{
    return reinterpret_cast<__gm__ uint64_t *>(ctx.comm->creditMems[ctx.rank] +
        TileXRGrouped::IpcEntryOffset(peer, fieldOffset));
}

__aicore__ inline __gm__ uint64_t *RemoteIpc(const ZcArgs &ctx, uint32_t peer, uint32_t fieldOffset)
{
    return reinterpret_cast<__gm__ uint64_t *>(ctx.comm->creditMems[peer] +
        TileXRGrouped::IpcEntryOffset(ctx.rank, fieldOffset));
}

__aicore__ inline bool SendZc(const ZcArgs &ctx, uint32_t core,
    AscendC::LocalTensor<uint8_t> wqe, AscendC::LocalTensor<uint8_t> ipc)
{
    const uint32_t slot = core < 7U ? core : core < 21U ? (core - 7U) / 2U : (core - 21U) / 2U;
    const uint32_t lane = core < 7U ? 0U : core < 21U ? 1U + (core - 7U) % 2U : 3U + (core - 21U) % 2U;
    const uint32_t peer = TileXRHybrid8::Peer(ctx.rank, slot);
    const auto part = TileXRHybrid8::Split(ctx.bytesPerPeer / 4U, TileXRHybrid8::FullmeshWeight(ctx.config),
        ctx.primaryWeight, ctx.secondaryWeight, lane);
    if (part.begin == part.end) return true;

    // 1) 等待对端进入本轮（确认对端上轮读取 output 的任务已全部结束，防写花）
    uint64_t observed = 0U;
    if (!WaitIpcToken(LocalIpc(ctx, peer, kEnterOffsetBytes), uint64_t(ctx.magic),
            ctx.waitIterations, ipc, observed, ctx.status)) {
        RecordStatus(ctx.status, core, kStatusCreditTimeout, lane, peer, observed);
        return false;
    }

    const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
    const uint32_t qp = TileXRHybrid8::Qp(ctx.rank, peer, lane);
    __gm__ TileXR::UDMAWQCtx *sq = TileXR::UDMAGetWQCtx(ctx.profileInfo, peer, qp);
    __gm__ TileXR::UDMAMemInfo *rmtMem = TileXR::UDMAGetRemoteMemInfo(ctx.profileInfo, peer, qp);
    if (sq == nullptr || rmtMem == nullptr || rmtMem->eidAddr == 0U ||
        sq->bufAddr == 0U || sq->headAddr == 0U || sq->tailAddr == 0U ||
        sq->wqeCntAddr == 0U || sq->dbAddr == 0U ||
        sq->depth != TileXR::TILEXR_UDMA_SQ_BB_COUNT) {
        RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, TileXR::TILEXR_UDMA_STATUS_INVALID);
        return false;
    }

    __ubuf__ uint8_t *wqeBytes = reinterpret_cast<__ubuf__ uint8_t *>(wqe.GetPhyAddr());
    uint32_t curHead = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->headAddr), 0);
    uint32_t wqeCnt = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->wqeCntAddr), 0);
    const uint32_t chunkBytes = TileXRHybrid8::ChunkBytes(ctx.config);
    const uint32_t batchLimit = TileXRHybrid8::Batch(ctx.config);
    const uint64_t remoteBase = uint64_t(ctx.rank) * ctx.bytesPerPeer;
    const __gm__ uint8_t *localBase = ctx.input + uint64_t(peer) * ctx.bytesPerPeer;

    uint64_t offset = part.begin;
    uint32_t prevFrontier = 0U;
    bool hasPending = false;
    while (offset < part.end) {
        const uint32_t tail = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->tailAddr), 0);
        if (curHead - tail > sq->depth || batchLimit > sq->depth - (curHead - tail)) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, TileXR::TILEXR_UDMA_STATUS_SQ_FULL);
            return false;
        }
        for (uint32_t n = 0U; n < batchLimit && offset < part.end; ++n) {
            const uint64_t remaining = part.end - offset;
            const uint64_t bytes = remaining < chunkBytes ? remaining : chunkBytes;
            const bool lastInBatch = (n + 1U == batchLimit) || (offset + bytes >= part.end);
            const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION : 0U;
            __gm__ uint8_t *remoteAddr = TileXR::UDMAProfileRegisteredAddr(
                ctx.registry, peer, kWorkspaceRegion, remoteBase + offset);
            __gm__ uint8_t *localAddr = const_cast<__gm__ uint8_t *>(localBase + offset);
            TileXR::UDMAClearWqeScratch(wqeBytes, TileXR::TILEXR_UDMA_WQE_BB_BYTES);
            TileXR::UDMAFillSqeCtx<TileXR::UDMAOpcode::WRITE>(
                reinterpret_cast<__ubuf__ TileXR::UDMASqeCtx *>(wqeBytes),
                remoteAddr, rmtMem, curHead, sqeFlag);
            TileXR::UDMAFillSgeCtx(
                reinterpret_cast<__ubuf__ TileXR::UDMASgeCtx *>(wqeBytes + sizeof(TileXR::UDMASqeCtx)),
                bytes, localAddr, sq->localTokenId);
            TileXR::UDMAPublishWqe(wqe, sq, curHead, 1U);
            curHead += 1U;
            if (lastInBatch) wqeCnt += 1U;
            offset += bytes;
        }
        st_dev(curHead, reinterpret_cast<__gm__ uint32_t *>(sq->headAddr), 0);
        st_dev(wqeCnt, reinterpret_cast<__gm__ uint32_t *>(sq->wqeCntAddr), 0);
        TileXR::UDMAMemoryBarrier();
        st_dev(curHead, reinterpret_cast<__gm__ uint32_t *>(sq->dbAddr), 0);
        const uint32_t curFrontier = curHead;
        if (hasPending) {
            const uint32_t st = TileXR::UDMAProfileQuietStatusOnQpUntil(
                ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
            if (st != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, st);
                return false;
            }
        }
        prevFrontier = curFrontier;
        hasPending = true;
    }
    if (hasPending) {
        const uint32_t st = TileXR::UDMAProfileQuietStatusOnQpUntil(
            ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, prevFrontier);
        if (st != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, st);
            return false;
        }
    }
    // 2) 本 lane 全部载荷已由硬件 CQE 确认落盘对端 output，发 1 条 IPC Ready
    PublishIpcToken(RemoteIpc(ctx, peer, kLaneReadyBaseOffset + lane * kLaneReadyStride),
        uint64_t(ctx.magic), ipc);
    if (ctx.routeCycles != nullptr) {
        const uint64_t elapsed = static_cast<uint64_t>(AscendC::GetSystemCycle()) - tStart;
        ctx.routeCycles[core] = elapsed;
    }
    return true;
}

__aicore__ inline bool ReceiveZc(const ZcArgs &ctx, uint32_t core, AscendC::LocalTensor<uint8_t> ipc)
{
    const uint32_t peer = core - TileXRHybrid8::kSendCores;
    if (peer == ctx.rank) {
        if (ctx.firstInvocation) {
            if (!TileXR::SDMAPrewarmSqPages(ctx.comm, 8U, ipc)) {
                RecordStatus(ctx.status, core, kStatusSdmaPrewarmFailed, 0U, peer, 0U);
                return false;
            }
        }
        const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
        const uint64_t ev = TileXR::SDMACopyNbi(ctx.comm,
            ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
            ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
            ctx.bytesPerPeer, peer);
        if (ev == 0U || !TileXR::SDMAWait(ctx.comm, ev, peer)) {
            RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, ev);
            return false;
        }
        if (ctx.routeCycles != nullptr) {
            ctx.routeCycles[core] = static_cast<uint64_t>(AscendC::GetSystemCycle()) - tStart;
        }
        return true;
    }

    // 通知对端：本卡已进入本轮，允许直写本卡 output
    PublishIpcToken(RemoteIpc(ctx, peer, kEnterOffsetBytes), uint64_t(ctx.magic), ipc);

    bool done[TileXRHybrid8::kLanes] = {};
    uint32_t remaining = 0U;
    for (uint32_t lane = 0U; lane < TileXRHybrid8::kLanes; ++lane) {
        const auto part = TileXRHybrid8::Split(ctx.bytesPerPeer / 4U, TileXRHybrid8::FullmeshWeight(ctx.config),
            ctx.primaryWeight, ctx.secondaryWeight, lane);
        if (part.begin == part.end) done[lane] = true;
        else ++remaining;
    }
    uint64_t idle = 0U;
    while (remaining > 0U && idle < ctx.waitIterations) {
        bool progressed = false;
        for (uint32_t lane = 0U; lane < TileXRHybrid8::kLanes; ++lane) {
            if (done[lane]) continue;
            const uint64_t ready = LoadIpcToken(LocalIpc(ctx, peer, kLaneReadyBaseOffset + lane * kLaneReadyStride), ipc);
            if (ready >= uint64_t(ctx.magic)) {
                done[lane] = true;
                --remaining;
                progressed = true;
            }
        }
        idle = progressed ? 0U : idle + 1U;
        if (!progressed && (idle & 1023U) == 0U && LoadIpcToken(ctx.status, ipc) != 0U) return false;
    }
    if (remaining > 0U) {
        RecordStatus(ctx.status, core, kStatusReadyTimeout, 0U, peer, remaining);
        return false;
    }
    return true;
}
} // namespace

extern "C" __global__ __aicore__ void tilexr_alltoall_zc8_kernel(
    GM_ADDR commArgsGM, GM_ADDR profileInfoGM, GM_ADDR profileRegistryGM,
    GM_ADDR inputGM, GM_ADDR outputGM, GM_ADDR statusGM, GM_ADDR routeCyclesGM,
    uint64_t bytesPerPeer, uint64_t waitIterations, int64_t magic,
    uint32_t rank, uint32_t primaryWeight, uint32_t secondaryWeight,
    uint32_t config, uint32_t firstInvocation)
{
    const uint32_t core = static_cast<uint32_t>(AscendC::GetBlockIdx());
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::TPosition::VECCALC> wqeBuf;
    AscendC::TBuf<AscendC::TPosition::VECCALC> ipcBuf;
    pipe.InitBuffer(wqeBuf, TileXR::TILEXR_UDMA_WQE_SCRATCH_BYTES);
    pipe.InitBuffer(ipcBuf, kIpcBufferBytes);
    auto wqeLocal = wqeBuf.Get<uint8_t>();
    auto ipcLocal = ipcBuf.Get<uint8_t>();

    ZcArgs ctx {
        reinterpret_cast<const __gm__ TileXR::CommArgs *>(commArgsGM),
        reinterpret_cast<__gm__ TileXR::UDMAInfo *>(profileInfoGM),
        reinterpret_cast<const __gm__ TileXR::TileXRUDMAProfileRegistry *>(profileRegistryGM),
        reinterpret_cast<__gm__ uint8_t *>(inputGM),
        reinterpret_cast<__gm__ uint8_t *>(outputGM),
        reinterpret_cast<__gm__ uint64_t *>(statusGM),
        reinterpret_cast<__gm__ uint64_t *>(routeCyclesGM),
        bytesPerPeer, waitIterations, magic, rank, primaryWeight, secondaryWeight, config, firstInvocation,
    };
    if (LoadIpcToken(ctx.status, ipcLocal) != 0U) return;
    if (core < TileXRHybrid8::kSendCores) SendZc(ctx, core, wqeLocal, ipcLocal);
    else ReceiveZc(ctx, core, ipcLocal);
}
'''

ZC_HOST_CPP = r'''#include <acl/acl.h>
#include <runtime/kernel.h>
#include <tilexr/comm/api.h>
#include <tilexr/comm/udma/registry.h>
#include <alltoall_hybrid8_config.h>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr uint32_t kElfMagic = 0x41415246U;
void Check(int s, const char *m) { if (s != 0) throw std::runtime_error(std::string(m) + ": " + std::to_string(s)); }
uint64_t Num(const char *s) {
    char *e = nullptr; errno = 0; auto v = std::strtoull(s, &e, 10);
    if (errno || !e || *e) throw std::runtime_error("bad num");
    return v;
}
uint32_t Val(uint32_t src, uint32_t dst, uint64_t idx, uint32_t round) {
    if (round % 7U == 0U) return 0U;
    if (round % 7U == 1U) return UINT32_MAX;
    uint32_t v = static_cast<uint32_t>(idx) * 2654435761U;
    v ^= src * 2246822519U; v ^= dst * 3266489917U;
    return v ^ (round * 668265263U);
}
struct alignas(8) LaunchArgs {
    void *commArgs; void *profileInfo; void *profileRegistry;
    void *input; void *output; void *status; void *routeCycles;
    uint64_t bytesPerPeer; uint64_t waitIterations; int64_t magic;
    uint32_t rank; uint32_t primaryWeight; uint32_t secondaryWeight;
    uint32_t config; uint32_t firstInvocation;
};
}

int main(int argc, char **argv) {
    int rank = -1;
    try {
        // Usage: zc_driver RANK KERNEL_O PEER_BYTES CHECKS WARMUP ITERS CHUNK_KIB BATCH WF WC6 WC2 GUARD_OFFSET
        if (argc != 13) return 2;
        rank = static_cast<int>(Num(argv[1]));
        const std::string kernelPath = argv[2];
        const uint64_t peerBytes = Num(argv[3]);
        const uint64_t checks = Num(argv[4]), warmup = Num(argv[5]), iters = Num(argv[6]);
        const uint32_t chunkKiB = static_cast<uint32_t>(Num(argv[7]));
        const uint32_t batch = static_cast<uint32_t>(Num(argv[8]));
        const uint32_t wf = static_cast<uint32_t>(Num(argv[9]));
        const uint32_t wc6 = static_cast<uint32_t>(Num(argv[10]));
        const uint32_t wc2 = static_cast<uint32_t>(Num(argv[11]));
        const uint64_t guardOff = Num(argv[12]);

        Check(aclInit(nullptr), "aclInit");
        Check(aclrtSetDevice(rank), "aclrtSetDevice");
        aclrtStream stream = nullptr;
        Check(aclrtCreateStream(&stream), "aclrtCreateStream");
        TileXRCommPtr comm = nullptr;
        Check(TileXRCommInitRankWithSharedQpDomain(0, 8, rank, &comm), "comm init");

        // Load external AICore kernel
        std::ifstream kf(kernelPath, std::ios::binary | std::ios::ate);
        if (!kf) throw std::runtime_error("open kernel failed");
        std::vector<uint8_t> kbytes(static_cast<size_t>(kf.tellg()));
        kf.seekg(0); kf.read(reinterpret_cast<char *>(kbytes.data()), kbytes.size());
        rtDevBinary_t bin {}; bin.data = kbytes.data(); bin.length = static_cast<uint32_t>(kbytes.size()); bin.magic = kElfMagic;
        void *binHandle = nullptr; uint8_t stub = 0U;
        Check(rtDevBinaryRegister(&bin, &binHandle), "rtDevBinaryRegister");
        Check(rtFunctionRegister(binHandle, &stub, "tilexr_alltoall_zc8_kernel", "tilexr_alltoall_zc8_kernel", 0U), "rtFunctionRegister");

        const size_t total = static_cast<size_t>(peerBytes * 8U);
        const size_t perPeer = static_cast<size_t>(peerBytes / 4U);
        const size_t elements = total / 4U;
        void *inAlloc = nullptr, *outAlloc = nullptr, *statusDev = nullptr, *cycDev = nullptr;
        Check(aclrtMalloc(&inAlloc, total + 2U * guardOff, ACL_MEM_MALLOC_HUGE_FIRST), "inAlloc");
        Check(aclrtMalloc(&outAlloc, total + 2U * guardOff, ACL_MEM_MALLOC_HUGE_FIRST), "outAlloc");
        Check(aclrtMalloc(&statusDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST), "statusDev");
        Check(aclrtMalloc(&cycDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST), "cycDev");
        Check(aclrtMemset(statusDev, 4096, 0, 4096), "status zero");
        Check(aclrtMemset(cycDev, 4096, 0, 4096), "cyc zero");

        auto input = static_cast<uint8_t *>(inAlloc) + guardOff;
        auto output = static_cast<uint8_t *>(outAlloc) + guardOff;

        // Register output directly as UDMA Profile Region 0!
        uint32_t qpCount = 0U;
        Check(TileXRUDMAGetQpCount(comm, &qpCount), "qpCount");
        TileXR::TileXRUDMAProfileDesc desc {};
        desc.reserved = static_cast<uint32_t>(TileXR::TileXRUDMAProfileKind::A5_GROUPED_ALLTOALL);
        desc.regionCount = 1U;
        desc.qpBindingCount = qpCount;
        desc.regions[0].base = output;
        desc.regions[0].bytes = total;
        if (guardOff > 0U) {
            desc.regions[0].registrationBase = static_cast<GM_ADDR>(outAlloc);
            desc.regions[0].registrationBytes = total + 2U * guardOff;
        }
        for (uint32_t q = 0U; q < qpCount; ++q) { desc.qpBindings[q] = {0U, 0U}; }
        TileXRUDMAProfileHandle prof = 0U;
        TileXR::TileXRUDMAProfileView view {};
        Check(TileXRUDMAProfileRegister(comm, &desc, &prof), "ProfileRegister(output)");
        Check(TileXRUDMAProfileQuery(comm, prof, &view), "ProfileQuery");

        GM_ADDR devArgs = nullptr;
        Check(TileXRGetCommArgsDev(comm, devArgs), "TileXRGetCommArgsDev");

        int64_t totalUb = 0;
        Check(aclrtGetDeviceInfo(static_cast<uint32_t>(rank), ACL_DEV_ATTR_UBUF_PER_VECTOR_CORE, &totalUb), "ub");
        rtTaskCfgInfo_t cfg {}; cfg.schemMode = RT_SCHEM_MODE_NORMAL;
        cfg.localMemorySize = static_cast<uint32_t>(totalUb - 64 * 1024);

        const uint32_t packedCfg = TileXRHybrid8::Pack(chunkKiB, batch, wf);
        bool first = true;
        auto launch = [&] {
            int64_t magic = 0;
            Check(TileXRCommNextMagic(comm, &magic), "NextMagic");
            LaunchArgs a {
                devArgs, view.infoDev, view.registryDev,
                input, output, statusDev, cycDev,
                peerBytes, UINT64_C(100000000), magic,
                static_cast<uint32_t>(rank), wc6, wc2, packedCfg, first ? 1U : 0U,
            };
            first = false;
            rtArgsEx_t ex {}; ex.args = &a; ex.argsSize = sizeof(a);
            Check(rtKernelLaunchWithFlagV2(&stub, TileXRHybrid8::kBlockDim, &ex, nullptr,
                static_cast<rtStream_t>(stream), 0U, &cfg), "launch");
        };
        auto checkStatus = [&] {
            Check(aclrtSynchronizeStream(stream), "sync");
            uint64_t st[5] = {};
            Check(aclrtMemcpy(st, sizeof(st), statusDev, sizeof(st), ACL_MEMCPY_DEVICE_TO_HOST), "st copy");
            if (st[0] != 0U) {
                throw std::runtime_error("dev status code=" + std::to_string(st[0]) +
                    " core=" + std::to_string(st[1]) + " lane=" + std::to_string(st[2]) +
                    " peer=" + std::to_string(st[3]) + " detail=" + std::to_string(st[4]));
            }
        };

        std::vector<uint32_t> hIn(elements), hOut(elements);
        auto prepare = [&](uint32_t rd) {
            for (uint32_t t = 0; t < 8U; ++t)
                for (size_t i = 0; i < perPeer; ++i) hIn[t * perPeer + i] = Val(rank, t, i, rd);
            Check(aclrtMemset(outAlloc, total + 2U * guardOff, 0xa7, total + 2U * guardOff), "poison");
            Check(aclrtMemcpy(input, total, hIn.data(), total, ACL_MEMCPY_HOST_TO_DEVICE), "upload");
        };
        auto validate = [&](uint32_t rd) {
            Check(aclrtMemcpy(hOut.data(), total, output, total, ACL_MEMCPY_DEVICE_TO_HOST), "download");
            for (uint32_t s = 0; s < 8U; ++s)
                for (size_t i = 0; i < perPeer; ++i)
                    if (hOut[s * perPeer + i] != Val(s, rank, i, rd))
                        throw std::runtime_error("mismatch src=" + std::to_string(s) + " idx=" + std::to_string(i));
            if (guardOff > 0U) {
                std::vector<uint8_t> g(guardOff);
                for (size_t off : {size_t(0), total + guardOff}) {
                    Check(aclrtMemcpy(g.data(), guardOff, static_cast<uint8_t *>(outAlloc) + off, guardOff, ACL_MEMCPY_DEVICE_TO_HOST), "g");
                    for (auto b : g) if (b != 0xa7) throw std::runtime_error("guard corrupted");
                }
            }
        };

        for (uint32_t rd = 0; rd < checks; ++rd) {
            prepare(rd); launch(); checkStatus(); validate(rd);
        }
        const uint32_t timedRd = static_cast<uint32_t>(checks) + 2U;
        prepare(timedRd);
        for (uint64_t i = 0; i < warmup; ++i) launch();
        checkStatus();
        Check(aclrtMemsetAsync(output, total, 0xa7, total, stream), "timed poison");
        aclrtEvent ev0 = nullptr, ev1 = nullptr;
        Check(aclrtCreateEvent(&ev0), "ev0"); Check(aclrtCreateEvent(&ev1), "ev1");
        std::cout << "{\"rank\":" << rank << ",\"batch\":0,\"phase\":\"timed_begin\"}" << std::endl;
        Check(aclrtRecordEvent(ev0, stream), "rec0");
        for (uint64_t i = 0; i < iters; ++i) launch();
        Check(aclrtRecordEvent(ev1, stream), "rec1");
        Check(aclrtSynchronizeStream(stream), "sync timed");
        std::cout << "{\"rank\":" << rank << ",\"batch\":0,\"phase\":\"timed_end\"}" << std::endl;
        float ms = 0.0F;
        Check(aclrtEventElapsedTime(&ms, ev0, ev1), "elapsed");
        checkStatus();
        validate(timedRd);

        uint64_t cyc[43] = {};
        Check(aclrtMemcpy(cyc, sizeof(cyc), cycDev, sizeof(cyc), ACL_MEMCPY_DEVICE_TO_HOST), "cyc copy");
        uint64_t fmMax = 0, c6Max = 0, c2Max = 0, selfCyc = cyc[35 + rank];
        for (int c = 0; c < 7; ++c) if (cyc[c] > fmMax) fmMax = cyc[c];
        for (int c = 7; c < 21; ++c) if (cyc[c] > c6Max) c6Max = cyc[c];
        for (int c = 21; c < 35; ++c) if (cyc[c] > c2Max) c2Max = cyc[c];
        const double us = double(ms) * 1000.0 / double(iters);
        std::cout << "{\"mode\":\"ZERO_COPY_VERIFIED\",\"rank\":" << rank
                  << ",\"us\":" << us
                  << ",\"rem_GBps\":" << double(peerBytes) * 7.0 / (us * 1000.0)
                  << ",\"alg_GBps\":" << double(peerBytes) * 8.0 / (us * 1000.0)
                  << ",\"fm_cyc\":" << fmMax << ",\"c6_cyc\":" << c6Max
                  << ",\"c2_cyc\":" << c2Max << ",\"self_cyc\":" << selfCyc
                  << ",\"guard\":" << guardOff << ",\"check\":\"PASS\"}" << std::endl;

        Check(TileXRUDMAProfileUnregister(comm, prof), "unreg");
        Check(aclrtDestroyEvent(ev0), "d0"); Check(aclrtDestroyEvent(ev1), "d1");
        Check(aclrtFree(inAlloc), "fi"); Check(aclrtFree(outAlloc), "fo");
        Check(aclrtFree(statusDev), "fs"); Check(aclrtFree(cycDev), "fc");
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
    spec = json.dumps({
        'kern_b64': base64.b64encode(ZC_KERNEL_CPP.encode()).decode(),
        'host_b64': base64.b64encode(ZC_HOST_CPP.encode()).decode(),
    })

    REMOTE = r'''import base64, concurrent.futures, hashlib, json, os, platform, re, shutil, signal, socket, subprocess, time
from pathlib import Path

assert platform.node() == 'hyperinstance-x5zzr-00003'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'b96dcddc-76fa-4b23-9c4b-add520c7cebc'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
root = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5ad4b6f3')
src = root / 'source'
bld = root / 'build'
work = root / 'zc-probe'
if work.exists(): shutil.rmtree(work)
work.mkdir(parents=True)

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not idle'

assert_idle()

# Parse 120 endpoints
rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rk in rootinfo['rank_list']:
    dev = int(rk['device_id'])
    for lv in rk['level_list']:
        ly, kt = int(lv['net_layer']), lv['net_type']
        if not (ly == 0 and kt == 'TOPO_FILE_DESC' or ly == 1 and kt == 'CLOS'): continue
        for a in lv['rank_addr_list']:
            if a.get('addr_type') != 'EID': continue
            nms = a['ports']
            role = 'fullmesh' if ly == 0 else 'clos' + str(len(nms))
            for nm in nms:
                u, p = map(int, nm.split('/'))
                ports.append(dict(device=dev, udie=u, port=p, role=role))
assert len(ports) == 120

def check_health():
    def one(pt):
        d, u, p = pt['device'], pt['udie'], pt['port']
        try:
            r = subprocess.run(['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-port_info',
                                '-i', str(d), '-u', str(u), '-p', str(p)], capture_output=True, text=True, timeout=10)
            v = dict(re.findall(r'^\s*(port_link|decoded_fail_block_num|retry_cnt|lstm_state):\s*(\w+)', r.stdout, re.M))
            if r.returncode == 0 and len(v) == 4:
                return (f'{d}/{u}/{p}', [v['port_link'], v['lstm_state'], int(v['decoded_fail_block_num'], 0), int(v['retry_cnt'], 0)])
        except Exception:
            pass
        return None
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        rows = dict(x for x in pool.map(one, ports) if x)
    for pt in ports:
        k = f"{pt['device']}/{pt['udie']}/{pt['port']}"
        if k not in rows:
            res = one(pt)
            if res:
                rows[res[0]] = res[1]
    inactive = [k for k, v in rows.items() if v[:2] != ['link', 'LINK_ACTIVE']]
    print(json.dumps(dict(stage='health', count=len(rows), inactive=inactive)), flush=True)
    assert len(rows) == 120 and not inactive, f'health failed: count={len(rows)} inactive={inactive[:5]}'
    return rows

def sample_ports_now(active_fn):
    def one(pt):
        b = active_fn()
        r = subprocess.run(['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
                            '-i', str(pt['device']), '-u', str(pt['udie']), '-p', str(pt['port']), '-time', '1000'],
                           capture_output=True, text=True, timeout=15)
        a = active_fn()
        vals = dict(re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9]+(?:\.[0-9]+)?)\s+MB/sec', r.stdout))
        if r.returncode != 0 or set(vals) != {'TX', 'RX'}: return None
        return dict(**pt, active=(b and a), TX=float(vals['TX']), RX=float(vals['RX']))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        return [x for x in pool.map(one, ports) if x]

def summarize_groups(samples):
    active = [x for x in samples if x['active']]
    out = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in active if x['role'] == role]
        if not sub: continue
        out.append(dict(
            role=role, n=len(sub),
            gt100=sum(1 for x in sub if x['TX'] > 100.0 or x['RX'] > 100.0),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            rx=[round(min(x['RX'] for x in sub), 1), round(sum(x['RX'] for x in sub) / len(sub), 1), round(max(x['RX'] for x in sub), 1)],
        ))
    return len(active), out

before = check_health()

# Part A: Official HCCL alltoall_test with AI_CPU (1 GiB/rank, -c 1 + 120-port routing)
hccl_bin = root / 'hccl_test/bin/alltoall_test'
assert hccl_bin.is_file()
henv = dict(os.environ)
henv['PATH'] = '/usr/local/openmpi/bin:/usr/local/Ascend/driver/tools:' + henv.get('PATH', '')
henv['LD_LIBRARY_PATH'] = ':'.join([
    str(cann / 'lib64'), str(cann / 'aarch64-linux/lib64'),
    '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common',
    '/usr/local/openmpi/lib', henv.get('LD_LIBRARY_PATH', ''),
])
henv['ASCEND_RT_VISIBLE_DEVICES'] = '0,1,2,3,4,5,6,7'
henv['ASCEND_GLOBAL_LOG_LEVEL'] = '3'
henv['ASCEND_PROCESS_LOG_PATH'] = str(work / 'plog-aicpu')
henv['HCCL_OP_EXPANSION_MODE'] = 'AI_CPU'
hr = subprocess.run([
    '/usr/local/openmpi/bin/mpirun', '--allow-run-as-root', '--oversubscribe', '--bind-to', 'none',
    '-np', '8', str(hccl_bin), '-p', '8', '-b', '1G', '-e', '1G', '-f', '2', '-d', 'int32',
    '-w', '10', '-n', '50', '-c', '1',
], env=henv, capture_output=True, text=True, timeout=240)
arow = None
for ln in hr.stdout.splitlines():
    m = re.match(r'^\s*(\d+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*(\w+)', ln)
    if m:
        arow = dict(bytes=int(m.group(1)), us=float(m.group(2)), alg_GBps=float(m.group(3)),
                    rem_GBps=round(float(m.group(3)) * 7.0 / 8.0, 2), chk=m.group(4))
print(json.dumps(dict(stage='hccl_aicpu', rc=hr.returncode, row=arow)), flush=True)
assert_idle()

# Part B: Compile isolated Zero-Copy kernel & host driver
spec = json.loads(base64.b64decode('__SPEC_B64__').decode())
(work / 'zc_kernel.cpp').write_bytes(base64.b64decode(spec['kern_b64']))
(work / 'zc_driver.cpp').write_bytes(base64.b64decode(spec['host_b64']))

linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
opts += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]
opts += ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src/'3rdparty', src/'include', src/'src/collectives/kernels']]
cr = subprocess.run(['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(work/'zc_kernel.cpp'), '-o', str(work/'zc_raw.o')], capture_output=True, text=True, timeout=120)
assert cr.returncode == 0, 'zc kernel compile: ' + cr.stderr[-500:]
subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', str(work/'zc_raw.o'), '--static', '--allow-multiple-definition', '-o', str(work/'zc_kernel.o')], check=True, timeout=30)

rpaths = ':'.join([
    str(bld/'src/comm'), str(bld/'src/collectives'), str(bld/'src/diagnostics'),
    str(cann/'lib64'), str(cann/'aarch64-linux/lib64'),
    '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common',
])
# Also check exact kernel SHA
print(json.dumps(dict(stage='zc_build_k', kernel_sha=hashlib.sha256((work/'zc_kernel.o').read_bytes()).hexdigest()[:16])), flush=True)

gxx = [
    'g++', '-std=c++14', '-O2', str(work/'zc_driver.cpp'),
    '-I' + str(src/'include'), '-I' + str(src/'src/comm'), '-I' + str(src/'src/collectives/kernels'),
    '-I' + str(cann/'aarch64-linux/include'),
    '-I' + str(cann/'aarch64-linux/pkg_inc'),
    '-I' + str(cann/'aarch64-linux/pkg_inc/runtime'),
    '-L' + str(bld/'src/comm'), '-L' + str(cann/'lib64'), '-L' + str(cann/'aarch64-linux/lib64'),
    '-L/usr/local/Ascend/driver/lib64/driver', '-L/usr/local/Ascend/driver/lib64/common',
    '-Wl,-rpath,' + rpaths, '-Wl,-rpath-link,' + rpaths,
    '-ltile-comm', '-lascendcl', '-lruntime', '-o', str(work/'zc_driver'),
]
gr = subprocess.run(gxx, capture_output=True, text=True, timeout=120)
assert gr.returncode == 0, 'zc host compile: ' + gr.stderr[-600:]
print(json.dumps(dict(stage='zc_build_ok', bin_sha=hashlib.sha256((work/'zc_driver').read_bytes()).hexdigest()[:16])), flush=True)

def run_zc(tag, chunk, batch, weights, iters=400, guard=512, sample=False):
    assert_idle()
    rdir = work / ('run-' + tag)
    rdir.mkdir()
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = rpaths + ':' + env.get('LD_LIBRARY_PATH', '')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
        ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',
        ASCEND_GLOBAL_LOG_LEVEL='3',
        ASCEND_PROCESS_LOG_PATH=str(rdir / 'plog'),
    )
    procs, handles = [], []
    for rk in range(8):
        f = (rdir / f'rank{rk}.log').open('w'); handles.append(f)
        procs.append(subprocess.Popen([
            str(work/'zc_driver'), str(rk), str(work/'zc_kernel.o'),
            '134217728', '8', '10', str(iters), str(chunk), str(batch),
            str(weights[0]), str(weights[1]), str(weights[2]), str(guard),
        ], env=env, stdout=f, stderr=subprocess.STDOUT))
    def wstate():
        b, e = [], []
        for rk in range(8):
            t = (rdir / f'rank{rk}.log').read_text(errors='replace')
            b.append('"timed_begin"' in t); e.append('"timed_end"' in t)
        return all(b), any(e)
    samples = []
    if sample:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 120:
            if any(p.poll() is not None for p in procs): break
            if wstate() == (True, False):
                time.sleep(0.5)
                samples = sample_ports_now(lambda: wstate() == (True, False))
                break
            time.sleep(0.25)
    t_wait = time.monotonic()
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=max(5, 360 - (time.monotonic() - t_wait))))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None: q.kill()
            rcs.append(-9)
    for f in handles: f.close()
    recs, errs = [], []
    for rk in range(8):
        for ln in (rdir / f'rank{rk}.log').read_text(errors='replace').splitlines():
            if 'FAIL' in ln and len(errs) < 2: errs.append(ln[:140])
            try:
                o = json.loads(ln)
                if isinstance(o, dict) and o.get('mode') == 'ZERO_COPY_VERIFIED': recs.append(o)
            except Exception: pass
    active_n, groups = summarize_groups(samples) if samples else (0, [])
    rems = sorted(round(o['rem_GBps'], 2) for o in recs)
    algs = sorted(round(o['alg_GBps'], 2) for o in recs)
    us_vals = [o['us'] for o in recs]
    skew = None
    if recs:
        skew = dict(
            fm_cyc=max(o['fm_cyc'] for o in recs),
            c6_cyc=max(o['c6_cyc'] for o in recs),
            c2_cyc=max(o['c2_cyc'] for o in recs),
            self_cyc=max(o['self_cyc'] for o in recs),
        )
    print(json.dumps(dict(
        stage='zc_verified', case=tag, weights=weights, chunk=chunk, batch=batch, iters=iters, guard=guard,
        ok=(all(rc == 0 for rc in rcs) and len(recs) == 8), val=len(recs),
        us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
        rem=[rems[0], rems[len(rems)//2], rems[-1]] if rems else None,
        alg=[algs[0], algs[len(algs)//2], algs[-1]] if algs else None,
        skew=skew, active=active_n, groups=groups, err=errs,
    )), flush=True)
    assert_idle()

# Run full 8/8 validated Zero-Copy benchmarks across all key topologies + guard=512 & guard=0 check!
run_zc('zc-fm-2m-b8', 2048, 8, [1, 0, 0], 400, 512, False)
run_zc('zc-fm-4m-b16', 4096, 16, [1, 0, 0], 400, 512, False)
run_zc('zc-clos-2m-b8', 2048, 8, [0, 6, 2], 400, 512, False)
run_zc('zc-hy-762', 2048, 8, [7, 6, 2], 400, 512, False)
run_zc('zc-hy-27-29-8', 2048, 8, [27, 29, 8], 400, 512, False)
run_zc('zc-xudie-35-29-0', 2048, 8, [35, 29, 0], 400, 512, False)
# Sustained 120-port physical sampling on Zero-Copy Pure Fullmesh & 15-port UDie-balanced (8/8 validated!)
run_zc('zc-fm-ports', 2048, 8, [1, 0, 0], 9000, 512, True)
run_zc('zc-hy-27-29-8-ports', 2048, 8, [27, 29, 8], 16000, 512, True)

after = check_health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters', matched=len(both), missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
'''

    r = subprocess.run(SSH + ['python3 -'], input=REMOTE.replace('__SPEC_B64__', base64.b64encode(spec.encode()).decode()),
                       capture_output=True, text=True, timeout=1400)
    (local / 'zc-probe-stdout.log').write_text(r.stdout, encoding='utf-8')
    (local / 'zc-probe-stderr.log').write_text(r.stderr, encoding='utf-8')
    for ln in r.stdout.splitlines():
        try:
            o = json.loads(ln)
            if isinstance(o, dict) and 'stage' in o:
                print(json.dumps(o), flush=True)
        except Exception:
            pass
    if r.returncode != 0:
        raise RuntimeError('zc_probe failed: ' + r.stderr[-600:])
