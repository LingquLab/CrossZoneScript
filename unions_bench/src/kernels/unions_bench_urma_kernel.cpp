/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：A5 Pod URMA（TileXR UDMA）后端低时延压测纯 AICore kernel。
 *   - 支持基础注册表（TileXRUDMARegistry）与 Shared QP Profile v3（TileXRUDMAProfileRegistry）双路径；
 *   - 物理 SQ 状态按 wqCtx->bufAddr 去重共享，完美兼容独占 QP（按 peer×qpIdx）与大规模 Shared QP（多 peer 共享同物理 SQ）；
 *   - 绕开默认逐条标量清零/逐条 S_MTE3+MTE3_S+Doorbell 开销：在 UB 连续预置批模板，用 SIMD Duplicate 清零，
 *     可选 A5 SIMT（TILEXR_UNIONS_ENABLE_SIMT=1）多线程并行填装批次 WQE，整批 1 次 S_MTE3 + 1 次连续写 SQ +
 *     1 次 MTE3_S + 1 次 st_dev 合并敲门铃；
 *   - 物理 SQ 的 head/tail/wqeCnt 驻留本核寄存器，高水位懒回收（Lazy CQ Reclaim），杜绝逐包 Quiet；
 *   - 接收专用核使用单次跨步 MTE2 + SIMD ReduceMin<float> 批量检测所有 peer/QP 独立接收槽，零发端 SyncAll；
 *   - 发送状态写入 statusOut[0]，接收状态独立写入 statusOut[1]，杜绝跨核写状态竞争。
 * 调用关系：由 unions_bench_main.cpp 通过 rtKernelLaunchWithFlagV2 启动。
 * 资源与生命周期：只操作已注册内存区域、SQ/CQ 队列与 Host 下发的配置/记录缓冲，不分配也不释放资源。
 */

#include "kernel_operator.h"
#include <tilexr/comm/args.h>
#include <tilexr/comm/udma/device/api.h>
#include <tilexr/diagnostics/device/clock.h>
#include "../common/unions_bench_abi.h"
#include "unions_bench_device_common.h"

namespace {

using namespace TileXR;
using namespace TileXR::UnionsBench;

constexpr uint32_t kWqeBytes = TILEXR_UDMA_WQE_BB_BYTES; // 64B（1 BB）
constexpr uint32_t kBatchBufBytes = kMaxBatchWqes * kWqeBytes; // 1024B
constexpr uint32_t kMaxTasksPerCore = 32U;
constexpr uint32_t kMaxPhysicalSqsPerCore = 16U;

// 物理 SQ 寄存器驻留状态（按 wqCtx->bufAddr 去重，Shared QP 多 peer 共用同一物理环状态）
struct SqRingState {
    __gm__ UDMAWQCtx* wqCtx = nullptr;
    uint32_t pollPe = 0U;
    uint32_t pollQpIdx = 0U;
    uint32_t curHead = 0U;
    uint32_t cachedTail = 0U;
    uint32_t wqeCnt = 0U;
    uint32_t totalPostedInRun = 0U;
    uint32_t sqDepth = TILEXR_UDMA_SQ_BB_COUNT;
    uint32_t localTokenId = 0U;
};

// 单条远端 peer 路由元数据（预读入寄存器，热循环零 GM 访存）
struct RemoteRouteMeta {
    uint32_t tokenEn = 0U;
    uint32_t rmtJettyType = 0U;
    uint32_t targetHint = 0U;
    uint32_t tpId = 0U;
    uint32_t rmtTid = 0U;
    uint32_t rmtTokenValue = 0U;
    uint64_t rmtEidL = 0U;
    uint64_t rmtEidH = 0U;
};

__attribute__((always_inline)) inline __aicore__ int32_t FindOrAddPhysicalSq(
    __gm__ UDMAInfo* udmaInfo, uint32_t pe, uint32_t qpIdx,
    SqRingState* rings, uint32_t& ringCount)
{
    __gm__ UDMAWQCtx* wq = UDMAGetWQCtx(udmaInfo, pe, qpIdx);
    if (wq == nullptr || wq->bufAddr == 0U || wq->headAddr == 0U ||
        wq->tailAddr == 0U || wq->wqeCntAddr == 0U || wq->dbAddr == 0U ||
        wq->depth != TILEXR_UDMA_SQ_BB_COUNT) {
        return -1;
    }
    // 若物理环缓冲地址已存在（Shared QP 场景），复用同一 SqRingState，保证 curHead/cachedTail 唯一真源
    for (uint32_t r = 0U; r < ringCount; ++r) {
        if (rings[r].wqCtx->bufAddr == wq->bufAddr) {
            return static_cast<int32_t>(r);
        }
    }
    if (ringCount >= kMaxPhysicalSqsPerCore) {
        return -1;
    }
    SqRingState& st = rings[ringCount];
    st.wqCtx = wq;
    st.pollPe = pe;
    st.pollQpIdx = qpIdx;
    st.curHead = ld_dev(reinterpret_cast<__gm__ uint32_t*>(wq->headAddr), 0);
    st.cachedTail = ld_dev(reinterpret_cast<__gm__ uint32_t*>(wq->tailAddr), 0);
    st.wqeCnt = ld_dev(reinterpret_cast<__gm__ uint32_t*>(wq->wqeCntAddr), 0);
    st.totalPostedInRun = 0U;
    st.sqDepth = wq->depth;
    st.localTokenId = wq->localTokenId;
    return static_cast<int32_t>(ringCount++);
}

__attribute__((always_inline)) inline __aicore__ bool LoadRemoteRouteMeta(
    __gm__ UDMAInfo* udmaInfo, uint32_t pe, uint32_t qpIdx, RemoteRouteMeta& meta)
{
    __gm__ UDMAMemInfo* mem = UDMAGetRemoteMemInfo(udmaInfo, pe, qpIdx);
    if (mem == nullptr || mem->eidAddr == 0U) {
        return false;
    }
    meta.tokenEn = mem->tokenValueValid ? 1U : 0U;
    meta.rmtJettyType = mem->rmtJettyType;
    meta.targetHint = mem->targetHint;
    meta.tpId = mem->tpn;
    meta.rmtTid = mem->tid;
    meta.rmtTokenValue = mem->rmtTokenValue;
    __gm__ uint64_t* rmtEid = reinterpret_cast<__gm__ uint64_t*>(mem->eidAddr);
    meta.rmtEidL = rmtEid[0];
    meta.rmtEidH = rmtEid[1];
    return true;
}

// 预填整批 UB 模板中的不变字段（SIMD 清零 + 仅在流切换时刷新路由字段）
__attribute__((always_inline)) inline __aicore__ void PrepareWqeBatchTemplate(
    const AscendC::LocalTensor<uint8_t>& batchUb,
    const SqRingState& ring,
    const RemoteRouteMeta& meta,
    UDMAOpcode opcode,
    uint32_t sqeFlag,
    uint32_t batchCount)
{
    SimdZeroUbU32(batchUb.ReinterpretCast<uint32_t>(), (batchCount * kWqeBytes) / sizeof(uint32_t));
    AscendC::SetFlag<AscendC::HardEvent::V_S>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::V_S>(EVENT_ID0);

    __ubuf__ uint8_t* base = reinterpret_cast<__ubuf__ uint8_t*>(batchUb.GetPhyAddr());
    for (uint32_t i = 0U; i < batchCount; ++i) {
        __ubuf__ UDMASqeCtx* sqe = reinterpret_cast<__ubuf__ UDMASqeCtx*>(base + i * kWqeBytes);
        sqe->opcode = static_cast<uint32_t>(opcode);
        sqe->flag = sqeFlag;
        sqe->tokenEn = meta.tokenEn;
        sqe->rmtJettyType = meta.rmtJettyType;
        sqe->targetHint = meta.targetHint;
        sqe->tpId = meta.tpId;
        sqe->sgeNum = 1U;
        sqe->rmtJettyOrSegId = meta.rmtTid;
        sqe->rmtTokenValue = meta.rmtTokenValue;
        sqe->rmtEidL = meta.rmtEidL;
        sqe->rmtEidH = meta.rmtEidH;

        __ubuf__ UDMASgeCtx* sge = reinterpret_cast<__ubuf__ UDMASgeCtx*>(
            base + i * kWqeBytes + sizeof(UDMASqeCtx));
        sge->tokenId = ring.localTokenId;
    }
}

#if defined(TILEXR_UNIONS_ENABLE_SIMT) && TILEXR_UNIONS_ENABLE_SIMT == 1
// A5 SIMT 多线程并行填装批次内 K 条 WQE 的变动字段，替代标量循环
__simt_vf__ __aicore__ inline void SimtPatchWqeBatchVf(
    __ubuf__ uint8_t* ubBase,
    uint32_t startHead,
    uint32_t sqDepth,
    uint64_t rmtBaseAddr,
    uint64_t locBaseAddr,
    uint64_t strideBytes,
    uint32_t chunkBytes,
    uint32_t lastChunkBytes,
    uint32_t batchCount)
{
    const uint32_t tid = AscendC::Simt::GetThreadIdx<0>();
    if (tid >= batchCount) {
        return;
    }
    const uint32_t h = startHead + tid;
    __ubuf__ UDMASqeCtx* sqe = reinterpret_cast<__ubuf__ UDMASqeCtx*>(ubBase + tid * kWqeBytes);
    __ubuf__ UDMASgeCtx* sge = reinterpret_cast<__ubuf__ UDMASgeCtx*>(
        ubBase + tid * kWqeBytes + sizeof(UDMASqeCtx));

    const uint64_t rmtAddr = rmtBaseAddr + static_cast<uint64_t>(tid) * strideBytes;
    const uint64_t locAddr = locBaseAddr + static_cast<uint64_t>(tid) * strideBytes;
    sqe->sqeBbIdx = h % sqDepth;
    sqe->owner = ((h / sqDepth) & 1U) == 0U ? 1U : 0U;
    sqe->rmtAddrLOrTokenId = static_cast<uint32_t>(rmtAddr & 0xFFFFFFFFULL);
    sqe->rmtAddrHOrTokenValue = static_cast<uint32_t>((rmtAddr >> 32U) & 0xFFFFFFFFULL);
    sge->len = (tid + 1U == batchCount) ? lastChunkBytes : chunkBytes;
    sge->va = locAddr;
}
#endif

// 将整批 K 条 64B WQE 一次推入 SQ 并合并敲 1 次门铃（仅 1 次 S_MTE3 + 1 次连续 DataCopy + 1 次 MTE3_S + 1 次 st_dev）
__attribute__((always_inline)) inline __aicore__ uint32_t PublishWqeBatchAndRing(
    AscendC::TPipe& pipe,
    __gm__ UDMAInfo* udmaInfo,
    SqRingState& ring,
    const AscendC::LocalTensor<uint8_t>& batchUb,
    uint64_t rmtBaseAddr,
    uint64_t locBaseAddr,
    uint64_t strideBytes,
    uint32_t chunkBytes,
    uint32_t lastChunkBytes,
    uint32_t batchCount,
    uint32_t inflightLimit)
{
    if (ring.totalPostedInRun + batchCount > kMaxSafeUdmaWqes) {
        return kBenchErrCqWrapGuard;
    }

    // 高水位懒回收：仅当在途数达到水位才刷新 GM head 并推进半窗 CQ
    const uint32_t effectiveLimit = inflightLimit < batchCount ? batchCount :
        (inflightLimit > ring.sqDepth - kMaxBatchWqes ? ring.sqDepth - kMaxBatchWqes : inflightLimit);
    if ((ring.curHead - ring.cachedTail) + batchCount > effectiveLimit) {
        st_dev(ring.curHead, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->headAddr), 0);
        st_dev(ring.wqeCnt, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->wqeCntAddr), 0);
        const uint32_t reclaimAdvance = effectiveLimit / 2U > batchCount ? (effectiveLimit / 2U) : batchCount;
        const uint32_t targetTail = ring.cachedTail + reclaimAdvance;
        const uint32_t targetClamped = (ring.curHead - targetTail <= ring.sqDepth) ? targetTail : ring.curHead;
        const uint32_t ret = UDMAPollCQUntilSqTail(udmaInfo, ring.pollPe, ring.pollQpIdx, targetClamped);
        if (ret != TILEXR_UDMA_STATUS_SUCCESS) {
            return ret;
        }
        ring.cachedTail = ld_dev(reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->tailAddr), 0);
    }

    // 填装批次内 K 条 WQE 的变动字段
    __ubuf__ uint8_t* ubBase = reinterpret_cast<__ubuf__ uint8_t*>(batchUb.GetPhyAddr());
#if defined(TILEXR_UNIONS_ENABLE_SIMT) && TILEXR_UNIONS_ENABLE_SIMT == 1
    AscendC::Simt::VF_CALL<SimtPatchWqeBatchVf>(
        AscendC::Simt::Dim3{kMaxBatchWqes, 1U, 1U},
        ubBase, ring.curHead, ring.sqDepth,
        rmtBaseAddr, locBaseAddr, strideBytes,
        chunkBytes, lastChunkBytes, batchCount);
#else
    for (uint32_t i = 0U; i < batchCount; ++i) {
        const uint32_t h = ring.curHead + i;
        __ubuf__ UDMASqeCtx* sqe = reinterpret_cast<__ubuf__ UDMASqeCtx*>(ubBase + i * kWqeBytes);
        __ubuf__ UDMASgeCtx* sge = reinterpret_cast<__ubuf__ UDMASgeCtx*>(
            ubBase + i * kWqeBytes + sizeof(UDMASqeCtx));
        const uint64_t rmtAddr = rmtBaseAddr + static_cast<uint64_t>(i) * strideBytes;
        const uint64_t locAddr = locBaseAddr + static_cast<uint64_t>(i) * strideBytes;
        sqe->sqeBbIdx = h % ring.sqDepth;
        sqe->owner = ((h / ring.sqDepth) & 1U) == 0U ? 1U : 0U;
        sqe->rmtAddrLOrTokenId = static_cast<uint32_t>(rmtAddr & 0xFFFFFFFFULL);
        sqe->rmtAddrHOrTokenValue = static_cast<uint32_t>((rmtAddr >> 32U) & 0xFFFFFFFFULL);
        sge->len = (i + 1U == batchCount) ? lastChunkBytes : chunkBytes;
        sge->va = locAddr;
    }
#endif

    // 整批仅 1 次 S_MTE3 -> 1 次连续 DataCopy 写 SQ 环（环尾最多拆 2 段）-> 1 次 MTE3_S -> 1 次敲门铃
    const uint32_t headIdx = ring.curHead % ring.sqDepth;
    const uint32_t firstBb = batchCount <= (ring.sqDepth - headIdx) ? batchCount : (ring.sqDepth - headIdx);
    const uint32_t firstBytes = firstBb * kWqeBytes;
    __gm__ uint8_t* firstDst = reinterpret_cast<__gm__ uint8_t*>(
        ring.wqCtx->bufAddr + static_cast<uint64_t>(headIdx) * kWqeBytes);

    SyncEvent<AscendC::HardEvent::S_MTE3>(pipe);
    {
        AscendC::GlobalTensor<uint8_t> sqGm;
        sqGm.SetGlobalBuffer(firstDst, firstBytes);
        AscendC::DataCopy(sqGm, batchUb, firstBytes);
    }
    if (firstBb < batchCount) {
        const uint32_t wrapBytes = (batchCount - firstBb) * kWqeBytes;
        AscendC::GlobalTensor<uint8_t> wrapGm;
        wrapGm.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(ring.wqCtx->bufAddr), wrapBytes);
        AscendC::DataCopy(wrapGm, batchUb[firstBytes], wrapBytes);
    }
    SyncEvent<AscendC::HardEvent::MTE3_S>(pipe);

    ring.curHead += batchCount;
    ring.wqeCnt += batchCount;
    ring.totalPostedInRun += batchCount;
    UDMARingDoorbell(ring.curHead, ring.wqCtx);
    return TILEXR_UDMA_STATUS_SUCCESS;
}

// 预填单条 WQE 槽位（用于多 peer 共享同一物理 SQ 时启动前一次性建模板）
__attribute__((always_inline)) inline __aicore__ void FillSingleWqeTemplate(
    __ubuf__ uint8_t* wqePtr,
    const SqRingState& ring,
    const RemoteRouteMeta& meta,
    UDMAOpcode opcode,
    uint32_t sqeFlag,
    uint64_t rmtAddr,
    uint64_t locAddr,
    uint32_t lenBytes)
{
    __ubuf__ UDMASqeCtx* sqe = reinterpret_cast<__ubuf__ UDMASqeCtx*>(wqePtr);
    __ubuf__ UDMASgeCtx* sge = reinterpret_cast<__ubuf__ UDMASgeCtx*>(wqePtr + sizeof(UDMASqeCtx));
    sqe->opcode = static_cast<uint32_t>(opcode);
    sqe->flag = sqeFlag;
    sqe->tokenEn = meta.tokenEn;
    sqe->rmtJettyType = meta.rmtJettyType;
    sqe->targetHint = meta.targetHint;
    sqe->tpId = meta.tpId;
    sqe->sgeNum = 1U;
    sqe->rmtJettyOrSegId = meta.rmtTid;
    sqe->rmtTokenValue = meta.rmtTokenValue;
    sqe->rmtEidL = meta.rmtEidL;
    sqe->rmtEidH = meta.rmtEidH;
    sqe->rmtAddrLOrTokenId = static_cast<uint32_t>(rmtAddr & 0xFFFFFFFFULL);
    sqe->rmtAddrHOrTokenValue = static_cast<uint32_t>((rmtAddr >> 32U) & 0xFFFFFFFFULL);
    sge->tokenId = ring.localTokenId;
    sge->len = lenBytes;
    sge->va = locAddr;
}

// 多 peer 合批提交：仅刷新每个槽位的 sqeBbIdx/owner（可选更新 token va），1 次 DataCopy + 1 次敲门铃提交全部 peer
__attribute__((always_inline)) inline __aicore__ uint32_t CommitCoalescedBatchAndRing(
    AscendC::TPipe& pipe,
    __gm__ UDMAInfo* udmaInfo,
    SqRingState& ring,
    const AscendC::LocalTensor<uint8_t>& ubTensor,
    uint32_t startSlot,
    uint32_t batchCount,
    uint32_t inflightLimit,
    bool updateSgeVa,
    uint64_t newSgeVa)
{
    if (ring.totalPostedInRun + batchCount > kMaxSafeUdmaWqes) {
        return kBenchErrCqWrapGuard;
    }

    const uint32_t effectiveLimit = inflightLimit < batchCount ? batchCount :
        (inflightLimit > ring.sqDepth - kMaxBatchWqes ? ring.sqDepth - kMaxBatchWqes : inflightLimit);
    if ((ring.curHead - ring.cachedTail) + batchCount > effectiveLimit) {
        st_dev(ring.curHead, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->headAddr), 0);
        st_dev(ring.wqeCnt, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->wqeCntAddr), 0);
        const uint32_t reclaimAdvance = effectiveLimit / 2U > batchCount ? (effectiveLimit / 2U) : batchCount;
        const uint32_t targetTail = ring.cachedTail + reclaimAdvance;
        const uint32_t targetClamped = (ring.curHead - targetTail <= ring.sqDepth) ? targetTail : ring.curHead;
        const uint32_t ret = UDMAPollCQUntilSqTail(udmaInfo, ring.pollPe, ring.pollQpIdx, targetClamped);
        if (ret != TILEXR_UDMA_STATUS_SUCCESS) {
            return ret;
        }
        ring.cachedTail = ld_dev(reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->tailAddr), 0);
    }

    __ubuf__ uint8_t* ubBase = reinterpret_cast<__ubuf__ uint8_t*>(ubTensor.GetPhyAddr())
        + static_cast<uint64_t>(startSlot) * kWqeBytes;
    for (uint32_t i = 0U; i < batchCount; ++i) {
        const uint32_t h = ring.curHead + i;
        __ubuf__ UDMASqeCtx* sqe = reinterpret_cast<__ubuf__ UDMASqeCtx*>(ubBase + i * kWqeBytes);
        sqe->sqeBbIdx = h % ring.sqDepth;
        sqe->owner = ((h / ring.sqDepth) & 1U) == 0U ? 1U : 0U;
        if (updateSgeVa) {
            __ubuf__ UDMASgeCtx* sge = reinterpret_cast<__ubuf__ UDMASgeCtx*>(
                ubBase + i * kWqeBytes + sizeof(UDMASqeCtx));
            sge->va = newSgeVa;
        }
    }

    const uint32_t headIdx = ring.curHead % ring.sqDepth;
    const uint32_t firstBb = batchCount <= (ring.sqDepth - headIdx) ? batchCount : (ring.sqDepth - headIdx);
    const uint32_t firstBytes = firstBb * kWqeBytes;
    const uint32_t srcByteOff = startSlot * kWqeBytes;
    __gm__ uint8_t* firstDst = reinterpret_cast<__gm__ uint8_t*>(
        ring.wqCtx->bufAddr + static_cast<uint64_t>(headIdx) * kWqeBytes);

    SyncEvent<AscendC::HardEvent::S_MTE3>(pipe);
    {
        AscendC::GlobalTensor<uint8_t> sqGm;
        sqGm.SetGlobalBuffer(firstDst, firstBytes);
        AscendC::DataCopy(sqGm, ubTensor[srcByteOff], firstBytes);
    }
    if (firstBb < batchCount) {
        const uint32_t wrapBytes = (batchCount - firstBb) * kWqeBytes;
        AscendC::GlobalTensor<uint8_t> wrapGm;
        wrapGm.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(ring.wqCtx->bufAddr), wrapBytes);
        AscendC::DataCopy(wrapGm, ubTensor[srcByteOff + firstBytes], wrapBytes);
    }
    SyncEvent<AscendC::HardEvent::MTE3_S>(pipe);

    ring.curHead += batchCount;
    ring.wqeCnt += batchCount;
    ring.totalPostedInRun += batchCount;
    UDMARingDoorbell(ring.curHead, ring.wqCtx);
    return TILEXR_UDMA_STATUS_SUCCESS;
}

// 退出前排空物理 SQ 上所有在途 WQE，并写回最新 head/wqeCnt
__attribute__((always_inline)) inline __aicore__ uint32_t DrainSqRingState(
    __gm__ UDMAInfo* udmaInfo, SqRingState& ring)
{
    st_dev(ring.curHead, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->headAddr), 0);
    st_dev(ring.wqeCnt, reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->wqeCntAddr), 0);
    if (ring.curHead == ring.cachedTail) {
        return TILEXR_UDMA_STATUS_SUCCESS;
    }
    const uint32_t ret = UDMAPollCQUntilSqTail(udmaInfo, ring.pollPe, ring.pollQpIdx, ring.curHead);
    if (ret == TILEXR_UDMA_STATUS_SUCCESS) {
        ring.cachedTail = ld_dev(reinterpret_cast<__gm__ uint32_t*>(ring.wqCtx->tailAddr), 0);
    }
    return ret;
}

__attribute__((always_inline)) inline __aicore__ __gm__ uint8_t* ResolveRegisteredBase(
    const __gm__ CommArgs* args,
    const __gm__ TileXRUDMAProfileRegistry* profileRegistry,
    uint32_t useProfile,
    int32_t targetRank,
    uint32_t regionIdx,
    uint64_t offset,
    uint64_t bytes)
{
    if (useProfile != 0U) {
        if (!UDMAProfileRegisteredRangeValid(profileRegistry, targetRank, regionIdx, offset, bytes)) {
            return nullptr;
        }
        return UDMAProfileRegisteredAddr(profileRegistry, targetRank, regionIdx, offset);
    }
    auto reg = GetUDMARegistry(args);
    if (!UDMARegisteredRangeValid(reg, targetRank, offset, bytes)) {
        return nullptr;
    }
    return UDMARegisteredRemoteAddr(reg, targetRank, offset);
}

} // namespace

extern "C" __global__ __aicore__ void tilexr_unions_bench_urma_kernel(
    GM_ADDR commArgsGM,
    GM_ADDR profileInfoGM,
    GM_ADDR profileRegistryGM,
    GM_ADDR configGM,
    GM_ADDR sendFlowsGM,
    GM_ADDR recvFlowsGM,
    GM_ADDR recordsGM,
    GM_ADDR statusGM)
{
    const uint32_t blockIdx = static_cast<uint32_t>(AscendC::GetBlockIdx());
    auto args = reinterpret_cast<const __gm__ CommArgs*>(commArgsGM);
    auto profileInfo = reinterpret_cast<__gm__ UDMAInfo*>(profileInfoGM);
    auto profileRegistry = reinterpret_cast<const __gm__ TileXRUDMAProfileRegistry*>(profileRegistryGM);
    auto cfgGm = reinterpret_cast<const __gm__ BenchRunConfig*>(configGM);
    auto sendFlows = reinterpret_cast<const __gm__ SendFlowEntry*>(sendFlowsGM);
    (void)recvFlowsGM;
    auto records = reinterpret_cast<__gm__ RoundTimestampRecord*>(recordsGM);
    auto statusOut = reinterpret_cast<__gm__ BenchStatusBlock*>(statusGM);

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> statusBuf;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tsBuf;
    pipe.InitBuffer(statusBuf, sizeof(BenchStatusBlock));
    pipe.InitBuffer(tsBuf, sizeof(RoundTimestampRecord));
    auto statusUb = statusBuf.Get<uint64_t>();
    auto tsUb = tsBuf.Get<uint64_t>();

    if (args == nullptr || cfgGm == nullptr || statusOut == nullptr) {
        return;
    }

    const BenchRunConfig cfg = LoadBenchRunConfig(cfgGm);
    if (cfg.magic != kBenchMagic || cfg.abiVersion != kBenchAbiVersion ||
        (cfg.backend != kBackendUrmaUdmaPut && cfg.backend != kBackendUrmaUdmaGet) ||
        cfg.sendFlowCount > kMaxSendFlowsPerRank || cfg.recvFlowCount > kMaxRecvFlowsPerRank ||
        cfg.windowRounds == 0U) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrInvalidConfig,
                0U, blockIdx, 0U, cfg.abiVersion, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    if (!TILEXR_UDMA_ARCH_SUPPORTED || !UDMAEnabled(args)) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                0U, blockIdx, 0U, args->extraFlag, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    __gm__ UDMAInfo* activeUdmaInfo = (cfg.useProfile != 0U) ? profileInfo : GetUDMAInfo(args);
    if (activeUdmaInfo == nullptr) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                0U, blockIdx, 0U, 1U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }
    if (cfg.useProfile != 0U && !UDMAProfileRegistryValid(args, activeUdmaInfo, profileRegistry)) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                0U, blockIdx, 0U, 2U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }
    if (cfg.useProfile == 0U && !UDMARegistryEnabled(args)) {
        if (blockIdx == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                0U, blockIdx, 0U, 3U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    const bool isRecvCore = (cfg.recvFlowCount > 0U && blockIdx == cfg.recvCoreIdx);
    const uint32_t totalRounds = cfg.warmupRounds + cfg.measuredRounds;

    // 接收专用核：独立写入 statusOut[1]，用单次跨步 MTE2 + SIMD ReduceMin<float> 批量扫描全部 Flag 槽
    if (isRecvCore) {
        __gm__ uint8_t* localFlagBase = ResolveRegisteredBase(
            args, profileRegistry, cfg.useProfile, args->rank, 0U,
            cfg.flagBaseOffset, static_cast<uint64_t>(cfg.recvFlowCount) * kFlagSlotStrideBytes);
        if (localFlagBase == nullptr) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrOutOfRange,
                0U, blockIdx, 0U, cfg.flagBaseOffset, 0U, 0U, 0U, 0U, 0, 0);
            return;
        }

        AscendC::TBuf<AscendC::QuePosition::VECCALC> flagBuf;
        AscendC::TBuf<AscendC::QuePosition::VECCALC> reduceOutBuf;
        AscendC::TBuf<AscendC::QuePosition::VECCALC> reduceWorkBuf;
        const uint32_t flagBytes = cfg.recvFlowCount * kFlagBlockBytes;
        const uint32_t workBytes = flagBytes < 256U ? 256U : flagBytes;
        pipe.InitBuffer(flagBuf, flagBytes);
        pipe.InitBuffer(reduceOutBuf, 32U);
        pipe.InitBuffer(reduceWorkBuf, workBytes);

        auto flagUb = flagBuf.Get<float>();
        auto reduceOutUb = reduceOutBuf.Get<float>();
        auto reduceWorkUb = reduceWorkBuf.Get<float>();

        uint32_t recordCursor = 0U;
        uint64_t warmupDoneCycle = 0U;
        uint64_t lastRecvCycle = 0U;
        uint32_t completedWindows = 0U;
        const uint32_t measuredWindows = cfg.measuredRounds / cfg.windowRounds;

        for (uint32_t round = cfg.windowRounds; round <= totalRounds; round += cfg.windowRounds) {
            uint64_t burstStartCycle = 0U;
            if (cfg.pacingMode == kPacingAlignedBurst && cfg.useClockSync != 0U) {
                int64_t targetTick = 0;
                const int clkRet = TileXRClockSleepUntilTick(
                    cfg.clockModel, cfg.periodNs, cfg.guardNs, targetTick);
                if (clkRet != TILEXR_SUCCESS) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrClockFailed,
                        completedWindows, blockIdx, 0U, static_cast<uint64_t>(clkRet),
                        0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
                    return;
                }
                burstStartCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
            }

            const bool ok = WaitAllRecvFlagsSimd(
                pipe, localFlagBase, cfg.recvFlowCount, round,
                cfg.flagPollBackoffCycles, cfg.maxWaitIterations,
                flagUb, reduceOutUb, reduceWorkUb);
            if (!ok) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchErrRecvTimeout,
                    completedWindows, blockIdx, 0U, round, 0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
                return;
            }
            const uint64_t doneCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
            lastRecvCycle = doneCycle;
            ++completedWindows;

            if (round == cfg.warmupRounds) {
                warmupDoneCycle = doneCycle;
            }

            if (round > cfg.warmupRounds && records != nullptr) {
                StoreTimestampRecordMte3(pipe, tsUb, records,
                    measuredWindows + recordCursor,
                    static_cast<uint64_t>(round - cfg.warmupRounds),
                    burstStartCycle, 0U, doneCycle);
                ++recordCursor;
            }
        }

        StoreStatusBlockMte3(pipe, statusUb, statusOut + 1, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, warmupDoneCycle, lastRecvCycle, 0, 0);
        return;
    }

    // 发送核：每个 AIV 按静态映射独占所属物理 SQ，零核间争抢
    constexpr uint32_t kCoalescedUbBytes = kMaxTasksPerCore * kWqeBytes; // 2048B
    AscendC::TBuf<AscendC::QuePosition::VECCALC> batchBuf;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> flagBatchBuf;
    pipe.InitBuffer(batchBuf, kCoalescedUbBytes);
    pipe.InitBuffer(flagBatchBuf, kCoalescedUbBytes);
    auto batchUb = batchBuf.Get<uint8_t>();
    auto flagBatchUb = flagBatchBuf.Get<uint8_t>();

    struct LocalQpTask {
        uint32_t flowId;
        uint32_t ringIndex;
        uint32_t batchK;
        uint32_t inflightW;
        uint64_t sliceBytes;
        uint64_t wqeChunkBytes;
        uint64_t rmtDataAddr;
        uint64_t locDataAddr;
        uint64_t rmtFlagAddr;
        uint32_t sendFlag;
        RemoteRouteMeta route;
    };

    SqRingState rings[kMaxPhysicalSqsPerCore];
    uint32_t ringCount = 0U;
    LocalQpTask tasks[kMaxTasksPerCore];
    uint32_t taskCount = 0U;

    const UDMAOpcode dataOpcode =
        (cfg.backend == kBackendUrmaUdmaPut) ? UDMAOpcode::WRITE : UDMAOpcode::READ;

    for (uint32_t f = 0U; f < cfg.sendFlowCount; ++f) {
        const SendFlowEntry flow = LoadSendFlowEntry(sendFlows + f);
        if (blockIdx < flow.coreBegin || blockIdx >= flow.coreBegin + flow.coreCount ||
            flow.qpCount == 0U || flow.coreCount == 0U) {
            continue;
        }
        const uint32_t localCore = blockIdx - flow.coreBegin;
        for (uint32_t lq = localCore; lq < flow.qpCount; lq += flow.coreCount) {
            if (taskCount >= kMaxTasksPerCore) {
                break;
            }
            const uint32_t absQp = flow.qpBegin + lq;
            const uint64_t baseSlice = flow.msgBytes / flow.qpCount;
            const uint64_t remBytes = flow.msgBytes % flow.qpCount;
            const uint64_t sliceBytes = baseSlice + (lq < remBytes ? 1U : 0U);
            const uint64_t sliceOffset = lq * baseSlice + (lq < remBytes ? lq : remBytes);
            if (sliceBytes == 0U) {
                continue;
            }

            __gm__ uint8_t* locPtr = ResolveRegisteredBase(
                args, profileRegistry, cfg.useProfile, args->rank, flow.localRegion,
                flow.srcOffset + sliceOffset, sliceBytes);
            __gm__ uint8_t* rmtPtr = ResolveRegisteredBase(
                args, profileRegistry, cfg.useProfile, flow.dstRank, flow.remoteRegion,
                flow.dstOffset + sliceOffset, sliceBytes);
            const uint64_t flagOff = flow.flagOffset + static_cast<uint64_t>(lq) * kFlagSlotStrideBytes;
            __gm__ uint8_t* rmtFlagPtr = (flow.sendFlagEnable != 0U)
                ? ResolveRegisteredBase(args, profileRegistry, cfg.useProfile,
                    flow.dstRank, 0U, flagOff, kFlagBlockBytes)
                : nullptr;

            if (locPtr == nullptr || rmtPtr == nullptr ||
                (flow.sendFlagEnable != 0U && rmtFlagPtr == nullptr)) {
                if (blockIdx == sendFlows[0].coreBegin) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrOutOfRange,
                        0U, blockIdx, f, absQp, 0U, 0U, 0U, 0U, 0, 0);
                }
                return;
            }

            const int32_t ringIdx = FindOrAddPhysicalSq(
                activeUdmaInfo, static_cast<uint32_t>(flow.dstRank), absQp, rings, ringCount);
            if (ringIdx < 0) {
                if (blockIdx == sendFlows[0].coreBegin) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                        0U, blockIdx, f, absQp, 0U, 0U, 0U, 0U, 0, 0);
                }
                return;
            }

            LocalQpTask& t = tasks[taskCount];
            t.flowId = f;
            t.ringIndex = static_cast<uint32_t>(ringIdx);
            t.batchK = (flow.batchDoorbell == 0U) ? 1U :
                (flow.batchDoorbell > kMaxBatchWqes ? kMaxBatchWqes : flow.batchDoorbell);
            t.inflightW = flow.inflightDepth == 0U ? 16U : flow.inflightDepth;
            t.sliceBytes = sliceBytes;
            t.wqeChunkBytes = (flow.wqeBytes == 0U || flow.wqeBytes > sliceBytes)
                ? sliceBytes : flow.wqeBytes;
            t.rmtDataAddr = reinterpret_cast<uint64_t>(rmtPtr);
            t.locDataAddr = reinterpret_cast<uint64_t>(locPtr);
            t.rmtFlagAddr = reinterpret_cast<uint64_t>(rmtFlagPtr);
            t.sendFlag = flow.sendFlagEnable;

            if (!LoadRemoteRouteMeta(activeUdmaInfo, static_cast<uint32_t>(flow.dstRank), absQp, t.route)) {
                if (blockIdx == sendFlows[0].coreBegin) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrUdmaNotReady,
                        0U, blockIdx, f, absQp, 0U, 0U, 0U, 0U, 0, 0);
                }
                return;
            }
            ++taskCount;
        }
    }

    if (taskCount == 0U) {
        if (blockIdx == 0U && cfg.recvFlowCount == 0U) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
                cfg.measuredRounds, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    __gm__ uint8_t* localTokenBase = ResolveRegisteredBase(
        args, profileRegistry, cfg.useProfile, args->rank, 0U,
        cfg.tokenTableOffset, static_cast<uint64_t>(totalRounds) * kFlagBlockBytes);
    if (localTokenBase == nullptr) {
        if (blockIdx == sendFlows[0].coreBegin) {
            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrOutOfRange,
                0U, blockIdx, 0U, cfg.tokenTableOffset, 0U, 0U, 0U, 0U, 0, 0);
        }
        return;
    }

    const bool isPrimarySender = (blockIdx == sendFlows[0].coreBegin);
    uint64_t totalSentBytes = 0U;
    uint64_t firstSendCycle = 0U;
    int64_t firstTickTarget = 0;
    int64_t lastTickTarget = 0;
    uint32_t recordCursor = 0U;

    // 判定是否启用「多 peer 共用单物理 SQ 一次性预建模板 + 合批敲门铃」快路径（覆盖全部 All2All）
    bool useCoalescedMultiPeer = (ringCount == 1U && taskCount > 1U && taskCount <= kMaxTasksPerCore);
    uint64_t coalescedRoundBytes = 0U;
    uint32_t coalescedFlagCount = 0U;
    uint32_t coalescedInflightW = 32U;
    if (useCoalescedMultiPeer) {
        for (uint32_t ti = 0U; ti < taskCount; ++ti) {
            if (tasks[ti].wqeChunkBytes < tasks[ti].sliceBytes || tasks[ti].sliceBytes > 0xFFFFFFFFULL) {
                useCoalescedMultiPeer = false;
                break;
            }
            coalescedRoundBytes += tasks[ti].sliceBytes;
            if (tasks[ti].inflightW > coalescedInflightW) {
                coalescedInflightW = tasks[ti].inflightW;
            }
        }
    }

    const bool singleTaskTemplateCached = (!useCoalescedMultiPeer && taskCount == 1U);
    if (useCoalescedMultiPeer) {
        // 仅启动前清零并填充 1 次全部 peer 的数据 WQE 与 Flag WQE 模板，热循环零清零、零重建
        SimdZeroUbU32(batchUb.ReinterpretCast<uint32_t>(), (taskCount * kWqeBytes) / sizeof(uint32_t));
        SimdZeroUbU32(flagBatchUb.ReinterpretCast<uint32_t>(), (taskCount * kWqeBytes) / sizeof(uint32_t));
        AscendC::SetFlag<AscendC::HardEvent::V_S>(EVENT_ID0);
        AscendC::WaitFlag<AscendC::HardEvent::V_S>(EVENT_ID0);

        __ubuf__ uint8_t* dataBase = reinterpret_cast<__ubuf__ uint8_t*>(batchUb.GetPhyAddr());
        __ubuf__ uint8_t* flagBase = reinterpret_cast<__ubuf__ uint8_t*>(flagBatchUb.GetPhyAddr());
        const SqRingState& ring0 = rings[0];
        for (uint32_t ti = 0U; ti < taskCount; ++ti) {
            const LocalQpTask& t = tasks[ti];
            FillSingleWqeTemplate(
                dataBase + ti * kWqeBytes, ring0, t.route, dataOpcode,
                TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION,
                t.rmtDataAddr, t.locDataAddr, static_cast<uint32_t>(t.sliceBytes));
            if (t.sendFlag != 0U) {
                FillSingleWqeTemplate(
                    flagBase + coalescedFlagCount * kWqeBytes, ring0, t.route, UDMAOpcode::WRITE,
                    TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION,
                    t.rmtFlagAddr, 0U, kFlagBlockBytes);
                ++coalescedFlagCount;
            }
        }
    } else if (singleTaskTemplateCached) {
        PrepareWqeBatchTemplate(batchUb, rings[tasks[0].ringIndex], tasks[0].route,
            dataOpcode, TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION, tasks[0].batchK);
    }

    for (uint32_t round = 1U; round <= totalRounds; ++round) {
        if (cfg.pacingMode == kPacingAlignedBurst && cfg.useClockSync != 0U) {
            int64_t targetTick = 0;
            const int clkRet = TileXRClockSleepUntilTick(
                cfg.clockModel, cfg.periodNs, cfg.guardNs, targetTick);
            if (clkRet != TILEXR_SUCCESS) {
                if (isPrimarySender) {
                    StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrClockFailed,
                        round - 1U, blockIdx, 0U, static_cast<uint64_t>(clkRet),
                        totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                }
                return;
            }
            if (round == cfg.warmupRounds + 1U) {
                firstTickTarget = targetTick;
            }
            lastTickTarget = targetTick;
        }

        const uint64_t roundStartCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (round == cfg.warmupRounds + 1U) {
            firstSendCycle = roundStartCycle;
        }

        const bool isWindowBoundary = (round % cfg.windowRounds) == 0U;
        const uint64_t roundTokenLocAddr =
            reinterpret_cast<uint64_t>(localTokenBase + static_cast<uint64_t>(round - 1U) * kFlagBlockBytes);

        if (useCoalescedMultiPeer) {
            SqRingState& ring0 = rings[0];
            for (uint32_t start = 0U; start < taskCount; start += kMaxBatchWqes) {
                const uint32_t cnt = (taskCount - start) < kMaxBatchWqes ? (taskCount - start) : kMaxBatchWqes;
                const uint32_t postRet = CommitCoalescedBatchAndRing(
                    pipe, activeUdmaInfo, ring0, batchUb, start, cnt, coalescedInflightW, false, 0U);
                if (postRet != TILEXR_UDMA_STATUS_SUCCESS) {
                    if (isPrimarySender) {
                        StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPostFailed,
                            round - 1U, blockIdx, start, postRet,
                            totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                    }
                    return;
                }
            }
            if (round > cfg.warmupRounds) {
                totalSentBytes += coalescedRoundBytes;
            }
            if (isWindowBoundary && coalescedFlagCount > 0U) {
                for (uint32_t start = 0U; start < coalescedFlagCount; start += kMaxBatchWqes) {
                    const uint32_t cnt = (coalescedFlagCount - start) < kMaxBatchWqes
                        ? (coalescedFlagCount - start) : kMaxBatchWqes;
                    const uint32_t flagRet = CommitCoalescedBatchAndRing(
                        pipe, activeUdmaInfo, ring0, flagBatchUb, start, cnt, coalescedInflightW,
                        true, roundTokenLocAddr);
                    if (flagRet != TILEXR_UDMA_STATUS_SUCCESS) {
                        if (isPrimarySender) {
                            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPostFailed,
                                round - 1U, blockIdx, start, flagRet,
                                totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                        }
                        return;
                    }
                }
            }
        } else {
            for (uint32_t ti = 0U; ti < taskCount; ++ti) {
                LocalQpTask& t = tasks[ti];
                SqRingState& ring = rings[t.ringIndex];
                if (!singleTaskTemplateCached) {
                    PrepareWqeBatchTemplate(batchUb, ring, t.route, dataOpcode,
                        TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION, t.batchK);
                }

                uint64_t off = 0U;
                while (off < t.sliceBytes) {
                    const uint64_t rem = t.sliceBytes - off;
                    const uint64_t fullChunks = (rem + t.wqeChunkBytes - 1U) / t.wqeChunkBytes;
                    const uint32_t curBatch = fullChunks < t.batchK
                        ? static_cast<uint32_t>(fullChunks) : t.batchK;
                    const uint64_t batchSpan = static_cast<uint64_t>(curBatch) * t.wqeChunkBytes;
                    const uint32_t lastLen = (batchSpan <= rem)
                        ? static_cast<uint32_t>(t.wqeChunkBytes)
                        : static_cast<uint32_t>(rem - static_cast<uint64_t>(curBatch - 1U) * t.wqeChunkBytes);

                    const uint32_t postRet = PublishWqeBatchAndRing(
                        pipe, activeUdmaInfo, ring, batchUb,
                        t.rmtDataAddr + off, t.locDataAddr + off,
                        t.wqeChunkBytes, static_cast<uint32_t>(t.wqeChunkBytes),
                        lastLen, curBatch, t.inflightW);
                    if (postRet != TILEXR_UDMA_STATUS_SUCCESS) {
                        if (isPrimarySender) {
                            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPostFailed,
                                round - 1U, blockIdx, t.flowId, postRet,
                                totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                        }
                        return;
                    }
                    off += (batchSpan < rem ? batchSpan : rem);
                }

                if (round > cfg.warmupRounds) {
                    totalSentBytes += t.sliceBytes;
                }

                if (isWindowBoundary && t.sendFlag != 0U) {
                    if (dataOpcode != UDMAOpcode::WRITE) {
                        PrepareWqeBatchTemplate(batchUb, ring, t.route, UDMAOpcode::WRITE,
                            TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION, 1U);
                    }
                    const uint32_t flagRet = PublishWqeBatchAndRing(
                        pipe, activeUdmaInfo, ring, batchUb,
                        t.rmtFlagAddr, roundTokenLocAddr,
                        0U, kFlagBlockBytes, kFlagBlockBytes, 1U, t.inflightW);
                    if (flagRet != TILEXR_UDMA_STATUS_SUCCESS) {
                        if (isPrimarySender) {
                            StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrPostFailed,
                                round - 1U, blockIdx, t.flowId, flagRet,
                                totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
                        }
                        return;
                    }
                    if (dataOpcode != UDMAOpcode::WRITE && singleTaskTemplateCached) {
                        PrepareWqeBatchTemplate(batchUb, ring, t.route, dataOpcode,
                            TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION, t.batchK);
                    }
                }
            }
        }

        const uint64_t roundIssueCycle = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (isPrimarySender && isWindowBoundary && round > cfg.warmupRounds && records != nullptr) {
            StoreTimestampRecordMte3(pipe, tsUb, records, recordCursor,
                static_cast<uint64_t>(round - cfg.warmupRounds),
                roundStartCycle, roundIssueCycle, 0U);
            ++recordCursor;
        }
    }

    // 统一排空每个去重后的物理 SQ，确保 Host 注销资源前零在途传输
    for (uint32_t r = 0U; r < ringCount; ++r) {
        const uint32_t drainRet = DrainSqRingState(activeUdmaInfo, rings[r]);
        if (drainRet != TILEXR_UDMA_STATUS_SUCCESS) {
            if (isPrimarySender) {
                StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchErrQuietFailed,
                    cfg.measuredRounds, blockIdx, r, drainRet,
                    totalSentBytes, 0U, firstSendCycle, 0U, firstTickTarget, lastTickTarget);
            }
            return;
        }
    }

    if (isPrimarySender) {
        StoreStatusBlockMte3(pipe, statusUb, statusOut, kBenchOk,
            cfg.measuredRounds, 0U, 0U, 0U, totalSentBytes, 0U,
            firstSendCycle, 0U, firstTickTarget, lastTickTarget);
    }
}
