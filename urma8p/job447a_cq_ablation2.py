# Copyright (c) 2026 TileXR Project.
# 第二轮单变量对照：直接观测 st_dev->ld_dev 陈旧 headAddr 与同一 QP 连续 CQE entryIdx，
# 并单变量验证 st_dev 后 dsb(DSB_DDR) 与回读同步（保持基线 WQE 标志与 CQE 数量不变）。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
import re

BUILD_CODE = r'''import hashlib, json, shutil, socket, struct, subprocess, tarfile, tempfile
from pathlib import Path

assert socket.gethostname() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
archive = base / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == 'a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195'
lib = base / 'build/src/collectives/libtilexr-collectives.so'
assert hashlib.sha256(lib.read_bytes()).hexdigest() == '4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'

DIAG_FN = r"""
constexpr uint32_t kStatusDiagHeadMismatch = 9U;
constexpr uint32_t kStatusDiagCqeNonSeq = 10U;

__aicore__ inline bool ReadCqeReady(__gm__ uint32_t *cqeWords, uint32_t expectedCqOwner,
    uint32_t &outEntry, uint32_t &outStatus)
{
    const uint32_t f = ld_dev(cqeWords, 0);
    const uint32_t idx = ld_dev(cqeWords + 1, 0) & 0xffffU;
    outEntry = idx;
    outStatus = (f >> 16) & 0xffffU;
    return ((f >> 2) & 1U) == expectedCqOwner;
}

__aicore__ inline uint32_t ReadPrevCqeEntry(__gm__ TileXR::UDMACQCtx *cq, uint32_t ci)
{
    if (ci == 0U) return 0x3fffU;
    const uint32_t prevSlot = (ci - 1U) % TileXR::TILEXR_UDMA_CQ_DEPTH;
    auto prevWords = reinterpret_cast<__gm__ uint32_t *>(cq->bufAddr + (uint64_t(prevSlot) << cq->baseBkShift));
    return ld_dev(prevWords + 1, 0) & 0x3fffU;
}

__aicore__ inline uint64_t FailureSnapshotV2(const KernelContext &ctx, uint32_t peer, uint32_t qp,
    uint32_t expHead, uint32_t rangHead, uint32_t frontier, uint32_t result, uint64_t cqeDiag)
{
    auto sq = TileXR::UDMAGetWQCtx(ctx.profileInfo, peer, qp);
    auto cq = TileXR::UDMAGetSCQCtx(ctx.profileInfo, peer, qp);
    const uint32_t tail = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->tailAddr), 0);
    const uint32_t ci = ld_dev(reinterpret_cast<__gm__ uint32_t *>(cq->tailAddr), 0);
    const uint32_t slot = ci % TileXR::TILEXR_UDMA_CQ_DEPTH;
    auto cqeWords = reinterpret_cast<__gm__ uint32_t *>(cq->bufAddr + (uint64_t(slot) << cq->baseBkShift));
    const uint32_t expectedCqOwner = ((ci / TileXR::TILEXR_UDMA_CQ_DEPTH) & 1U) == 0U ? 1U : 0U;
    uint32_t entry0 = 0U, st0 = 0U;
    const uint32_t r0 = ReadCqeReady(cqeWords, expectedCqOwner, entry0, st0) ? 1U : 0U;
    const uint32_t prevEntry = ReadPrevCqeEntry(cq, ci);
    const uint32_t rangDiff = (expHead - rangHead) & 0xfU;
    const uint32_t frontDiff = (expHead - frontier) & 0xfU;

    if (result != TileXR::TILEXR_UDMA_STATUS_CQ_TIMEOUT) {
        const uint32_t tag = result == TileXR::TILEXR_UDMA_STATUS_INVALID ? 0xFEU : (result & 0xFFU);
        const uint32_t tailIdx = tail % TileXR::TILEXR_UDMA_SQ_BB_COUNT;
        return (1ULL << 63) | (uint64_t(r0) << 62) |
            (uint64_t(tailIdx & 0x3fffU) << 48) |
            (uint64_t(entry0 & 0x3fffU) << 34) |
            (uint64_t(prevEntry & 0x3fffU) << 20) |
            (uint64_t(rangDiff) << 16) |
            (uint64_t(frontDiff) << 12) |
            (uint64_t((frontier - tail) & 0xfU) << 8) | tag;
    }

    const uint32_t lastIdx = expHead - 1U;
    const uint32_t lastSlot = lastIdx % TileXR::TILEXR_UDMA_SQ_BB_COUNT;
    const uint32_t expectedSqOwner = ((lastIdx / TileXR::TILEXR_UDMA_SQ_BB_COUNT) & 1U) == 0U ? 1U : 0U;
    auto sqWords = reinterpret_cast<__gm__ uint32_t *>(sq->bufAddr + (uint64_t(lastSlot) << sq->baseBkShift));
    const uint32_t sqW0 = ld_dev(sqWords, 0);
    const uint32_t sqOk = ((((sqW0 >> 31) & 1U) == expectedSqOwner) && ((sqW0 & 0xffffU) == lastSlot)) ? 1U : 0U;

    uint32_t r1 = r0;
    uint32_t entry1 = entry0, st1 = st0;
    if (!r1) {
        const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
        while (static_cast<uint64_t>(AscendC::GetSystemCycle()) - tStart < 10000000ULL) {
            if (ReadCqeReady(cqeWords, expectedCqOwner, entry1, st1)) { r1 = 1U; break; }
        }
    }
    uint32_t r2 = 0U;
    uint32_t entry2 = 0U, st2 = 0U;
    if (!r1) {
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        st_dev(expHead, reinterpret_cast<__gm__ uint32_t *>(sq->dbAddr), 0);
        const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
        while (static_cast<uint64_t>(AscendC::GetSystemCycle()) - tStart < 10000000ULL) {
            if (ReadCqeReady(cqeWords, expectedCqOwner, entry2, st2)) { r2 = 1U; break; }
        }
    }
    const uint32_t hadNonSeq = cqeDiag != 0ULL ? 1U : 0U;
    return (1ULL << 63) | (uint64_t(r0) << 62) | (uint64_t(r1) << 61) |
        (uint64_t(r2) << 60) | (uint64_t(sqOk) << 59) |
        (uint64_t((frontier - tail) & 0xfU) << 55) |
        (uint64_t(rangDiff) << 51) |
        (uint64_t(frontDiff) << 47) |
        (uint64_t(hadNonSeq) << 46) |
        (uint64_t(tail & 0x3fffU) << 32) |
        (uint64_t(slot & 0x3fffU) << 18) |
        (uint64_t(prevEntry & 0x3ffU) << 8) | 0xFFULL;
}
"""

def patch_kernel(text):
    anchor = "__aicore__ inline bool Send(const KernelContext &ctx, uint32_t core, uint32_t config,"
    assert anchor in text
    text = text.replace(anchor, DIAG_FN + "\n" + anchor, 1)

    old_loop_start = "    uint64_t offset = part.begin; uint32_t chunks = 0U;\n    while (offset < part.end) {"
    new_loop_start = """    uint64_t offset = part.begin; uint32_t chunks = 0U;
    auto sqDiag = TileXR::UDMAGetWQCtx(ctx.profileInfo, peer, qp);
    uint32_t expHead = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sqDiag->headAddr), 0);
    while (offset < part.end) {
        uint32_t batchPosted = 0U;"""
    assert old_loop_start in text
    text = text.replace(old_loop_start, new_loop_start, 1)

    old_inc = "            offset += bytes; ++chunks;"
    new_inc = "            offset += bytes; ++chunks; ++batchPosted;"
    assert old_inc in text
    text = text.replace(old_inc, new_inc, 1)

    old_flush_quiet = """        if (result == TileXR::TILEXR_UDMA_STATUS_SUCCESS)
            result = TileXR::UDMAProfileFlushQpDoorbell(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
        }
        const uint32_t frontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, frontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
        }"""
    new_flush_quiet = """        expHead += batchPosted + 1U;
        uint32_t rangHead = 0U;
        if (result == TileXR::TILEXR_UDMA_STATUS_SUCCESS)
            result = TileXR::UDMAProfileFlushQpDoorbellObs(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, rangHead);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusPostFailed, lane, peer, result); return false;
        }
        const uint32_t frontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        uint64_t cqeDiag = 0ULL;
        result = TileXR::UDMAProfileQuietStatusOnQpUntilObs(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, frontier, cqeDiag);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            const uint64_t detail = FailureSnapshotV2(ctx, peer, qp, expHead, rangHead, frontier, result, cqeDiag);
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, detail); return false;
        }
        if (rangHead != expHead || frontier != expHead) {
            const uint32_t tailNow = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sqDiag->tailAddr), 0);
            const uint64_t detail = (1ULL << 63) |
                (uint64_t(expHead & 0x3fffU) << 48) |
                (uint64_t(rangHead & 0x3fffU) << 34) |
                (uint64_t(frontier & 0x3fffU) << 20) |
                (uint64_t(tailNow & 0xfffU) << 8) | 0xFDULL;
            RecordStatus(ctx.status, core, kStatusDiagHeadMismatch, lane, peer, detail); return false;
        }
        if (cqeDiag != 0ULL) {
            RecordStatus(ctx.status, core, kStatusDiagCqeNonSeq, lane, peer, cqeDiag); return false;
        }"""
    assert old_flush_quiet in text
    text = text.replace(old_flush_quiet, new_flush_quiet, 1)
    return text

OBS_API_EXT = r"""
__aicore__ inline uint32_t UDMAProfileFlushQpDoorbellObs(
    const __gm__ CommArgs* args, __gm__ UDMAInfo* udmaInfo,
    const __gm__ TileXRUDMAProfileRegistry* registry, int sourceRank, uint32_t qpIdx,
    uint32_t &rangHead)
{
    if (!UDMAProfileRegistryValid(args, udmaInfo, registry) || sourceRank < 0 ||
        sourceRank >= args->rankSize || sourceRank == args->rank || qpIdx >= registry->qpCount) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    __gm__ UDMAWQCtx* qpCtxEntry = UDMAGetWQCtx(
        udmaInfo, static_cast<uint32_t>(sourceRank), qpIdx);
    if (qpCtxEntry == nullptr || qpCtxEntry->headAddr == 0U ||
        qpCtxEntry->tailAddr == 0U || qpCtxEntry->dbAddr == 0U ||
        qpCtxEntry->depth != TILEXR_UDMA_SQ_BB_COUNT) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    const uint32_t head = ld_dev(reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->headAddr), 0);
    const uint32_t tail = ld_dev(reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->tailAddr), 0);
    if (head - tail > qpCtxEntry->depth) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    rangHead = head;
    UDMARingDoorbell(head, qpCtxEntry);
    return TILEXR_UDMA_STATUS_SUCCESS;
}

__aicore__ inline uint32_t UDMAProfileQuietStatusOnQpUntilObs(
    const __gm__ CommArgs* args, __gm__ UDMAInfo* udmaInfo,
    const __gm__ TileXRUDMAProfileRegistry* registry,
    int sourceRank, uint32_t qpIdx, uint32_t completionFrontier, uint64_t &cqeDiag)
{
    cqeDiag = 0ULL;
    if (!UDMAProfileRegistryValid(args, udmaInfo, registry) || sourceRank < 0 ||
        sourceRank >= args->rankSize || sourceRank == args->rank || qpIdx >= registry->qpCount ||
        udmaInfo->scqPtr == 0U) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    __gm__ UDMAWQCtx* wqCtxEntry = UDMAGetWQCtx(udmaInfo, static_cast<uint32_t>(sourceRank), qpIdx);
    __gm__ UDMACQCtx* cqCtxEntry = UDMAGetSCQCtx(udmaInfo, static_cast<uint32_t>(sourceRank), qpIdx);
    if (wqCtxEntry == nullptr || cqCtxEntry == nullptr ||
        wqCtxEntry->bufAddr == 0U || wqCtxEntry->headAddr == 0U ||
        wqCtxEntry->tailAddr == 0U || wqCtxEntry->depth != TILEXR_UDMA_SQ_BB_COUNT ||
        cqCtxEntry->bufAddr == 0U || cqCtxEntry->tailAddr == 0U || cqCtxEntry->dbAddr == 0U ||
        cqCtxEntry->depth != TILEXR_UDMA_CQ_DEPTH || cqCtxEntry->baseBkShift >= 32U ||
        (1U << cqCtxEntry->baseBkShift) < sizeof(UDMACqeCtx)) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    UDMADeviceQueueState state;
    const uint32_t submittedHead = state.Load(wqCtxEntry->headAddr);
    const uint32_t submittedTail = state.Load(wqCtxEntry->tailAddr);
    if (submittedHead - submittedTail > wqCtxEntry->depth ||
        completionFrontier - submittedTail > wqCtxEntry->depth ||
        submittedHead - completionFrontier > wqCtxEntry->depth) {
        return TILEXR_UDMA_STATUS_INVALID;
    }
    const uint32_t cqeSize = 1U << cqCtxEntry->baseBkShift;
    uint32_t cqTail = state.Load(cqCtxEntry->tailAddr);
    uint32_t sqTail = submittedTail;
    uint32_t prevEntry = 0x3fffU;
    if (cqTail > 0U) {
        const uint32_t prevSlot = (cqTail - 1U) % TILEXR_UDMA_CQ_DEPTH;
        auto pw = reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->bufAddr + (uint64_t(prevSlot) << cqCtxEntry->baseBkShift));
        prevEntry = ld_dev(pw + 1, 0) & 0x3fffU;
    }
    while (sqTail != completionFrontier) {
        __gm__ UDMACqeCtx* cqeAddr = reinterpret_cast<__gm__ UDMACqeCtx*>(
            cqCtxEntry->bufAddr + cqeSize * (cqTail & (TILEXR_UDMA_CQ_DEPTH - 1U)));
        const bool previousOwner = ((cqTail / TILEXR_UDMA_CQ_DEPTH) & 1U) != 0U;
        UDMACompletion completion {};
        if (!UDMAWaitForCompletion(cqeAddr, previousOwner, state, completion, 0)) {
            return TILEXR_UDMA_STATUS_CQ_TIMEOUT;
        }
        if (completion.error != 0U) {
            return completion.error;
        }
        const uint32_t sqHead = state.Load(wqCtxEntry->headAddr);
        const uint32_t sqOutstanding = sqHead - sqTail;
        const uint32_t remainingToTarget = completionFrontier - sqTail;
        if (sqOutstanding == 0U || sqOutstanding > wqCtxEntry->depth ||
            remainingToTarget == 0U || remainingToTarget > sqOutstanding) {
            return TILEXR_UDMA_STATUS_INVALID;
        }
        const uint32_t tailIndex = sqTail % wqCtxEntry->depth;
        const uint32_t completedEntryIndex = completion.entryIdx % wqCtxEntry->depth;
        const uint32_t completedBb =
            (completedEntryIndex + wqCtxEntry->depth - tailIndex) % wqCtxEntry->depth + 1U;
        if (completedBb != 1U && cqeDiag == 0ULL) {
            cqeDiag = (1ULL << 63) |
                (uint64_t(tailIndex & 0x3fffU) << 48) |
                (uint64_t(completedEntryIndex & 0x3fffU) << 34) |
                (uint64_t(prevEntry & 0x3fffU) << 20) |
                (uint64_t(completedBb & 0xffU) << 12) |
                (uint64_t(remainingToTarget & 0xfU) << 8) | 0xFCULL;
        }
        if (completedBb == 0U || completedBb > remainingToTarget ||
            completedBb > sqOutstanding) {
            return TILEXR_UDMA_STATUS_INVALID;
        }
        prevEntry = completedEntryIndex & 0x3fffU;
        sqTail += completedBb;
        ++cqTail;
        state.Update(cqTail, sqTail, cqCtxEntry, wqCtxEntry);
    }
    return TILEXR_UDMA_STATUS_SUCCESS;
}
"""

def patch_api(text, mode):
    # mode: 'obs' | 'stdsb' | 'strb'
    anchor = "__aicore__ inline uint32_t UDMAProfileQuietStatusOnQpUntil("
    assert anchor in text
    text = text.replace(anchor, OBS_API_EXT + "\n" + anchor, 1)

    if mode == 'stdsb':
        old_store = """    __aicore__ inline void Store(uint64_t address, uint32_t value)
    {
        st_dev(value, reinterpret_cast<__gm__ uint32_t *>(address), 0);
    }"""
        new_store = """    __aicore__ inline void Store(uint64_t address, uint32_t value)
    {
        st_dev(value, reinterpret_cast<__gm__ uint32_t *>(address), 0);
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
    }"""
        assert old_store in text
        text = text.replace(old_store, new_store, 1)

        old_upd = """    st_dev(static_cast<uint32_t>(cqTail & 0xFFFFFFU),
        reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->dbAddr), 0);
}"""
        new_upd = """    st_dev(static_cast<uint32_t>(cqTail & 0xFFFFFFU),
        reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->dbAddr), 0);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
}"""
        assert old_upd in text
        text = text.replace(old_upd, new_upd, 1)

        old_db = """__aicore__ inline void UDMARingDoorbell(uint32_t curHead, __gm__ UDMAWQCtx* qpCtxEntry)
{
    st_dev(curHead, reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->dbAddr), 0);
}"""
        new_db = """__aicore__ inline void UDMARingDoorbell(uint32_t curHead, __gm__ UDMAWQCtx* qpCtxEntry)
{
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    st_dev(curHead, reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->dbAddr), 0);
}"""
        assert old_db in text
        text = text.replace(old_db, new_db, 1)

    elif mode == 'strb':
        old_store = """    __aicore__ inline void Store(uint64_t address, uint32_t value)
    {
        st_dev(value, reinterpret_cast<__gm__ uint32_t *>(address), 0);
    }"""
        new_store = """    __aicore__ inline void Store(uint64_t address, uint32_t value)
    {
        auto ptr = reinterpret_cast<__gm__ uint32_t *>(address);
        st_dev(value, ptr, 0);
        pipe_barrier(PIPE_ALL);
        dsb(DSB_DDR);
        for (uint32_t spin = 0U; spin < 1024U; ++spin) {
            if (ld_dev(ptr, 0) == value) break;
        }
    }"""
        assert old_store in text
        text = text.replace(old_store, new_store, 1)

        old_upd = """    st_dev(static_cast<uint32_t>(cqTail & 0xFFFFFFU),
        reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->dbAddr), 0);
}"""
        new_upd = """    st_dev(static_cast<uint32_t>(cqTail & 0xFFFFFFU),
        reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->dbAddr), 0);
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    for (uint32_t spin = 0U; spin < 1024U; ++spin) {
        if (ld_dev(reinterpret_cast<__gm__ uint32_t*>(cqCtxEntry->tailAddr), 0) == cqTail &&
            ld_dev(reinterpret_cast<__gm__ uint32_t*>(wqCtxEntry->tailAddr), 0) == sqTail) break;
    }
}"""
        assert old_upd in text
        text = text.replace(old_upd, new_upd, 1)

        old_db = """__aicore__ inline void UDMARingDoorbell(uint32_t curHead, __gm__ UDMAWQCtx* qpCtxEntry)
{
    st_dev(curHead, reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->dbAddr), 0);
}"""
        new_db = """__aicore__ inline void UDMARingDoorbell(uint32_t curHead, __gm__ UDMAWQCtx* qpCtxEntry)
{
    pipe_barrier(PIPE_ALL);
    dsb(DSB_DDR);
    st_dev(curHead, reinterpret_cast<__gm__ uint32_t*>(qpCtxEntry->dbAddr), 0);
}"""
        assert old_db in text
        text = text.replace(old_db, new_db, 1)

    return text

cann = Path('/usr/local/Ascend/ascend-toolkit/latest')
linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

variants = [
    ('v0_obs', 'obs', 'cq-exp-v2-obs'),
    ('v3_stdsb', 'stdsb', 'cq-exp-v2-stdsb'),
    ('v4_strb', 'strb', 'cq-exp-v2-strb'),
]
rows = []
for name, mode, vdir in variants:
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
        kfile.write_text(patch_kernel(kfile.read_text(encoding='utf-8')), encoding='utf-8')
        afile.write_text(patch_api(afile.read_text(encoding='utf-8'), mode), encoding='utf-8')
        opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src/'3rdparty', src/'include', k]]
        cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(kfile), '-o', 'hy.o']
        r = subprocess.run(cmd, cwd=d, text=True, capture_output=True, timeout=120)
        if r.returncode:
            raise RuntimeError(name + ': ' + ' | '.join([x[:200] for x in r.stderr.splitlines() if 'error:' in x][:3] or [r.stderr[-300:]]))
        data = (src / 'hy.o').read_bytes()
        assert data[:6] == bytes([127, 69, 76, 70, 2, 1])
        offset = struct.unpack_from('<Q', data, 40)[0]
        stride, count = struct.unpack_from('<HH', data, 58)
        sections = []
        for i in range(count):
            _, kind, flags, _, pos, size = struct.unpack_from('<IIQQQQ', data, offset + i * stride)
            if kind == 1 and (flags & 4) and size:
                sections.append(data[pos:pos + size])
        assert sections
        digest = hashlib.sha256(b''.join(sections)).hexdigest()
        path = base / vdir
        kernels = path / 'tilexr/kernels'
        kernels.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(lib, path / lib.name)
        obj = kernels / 'tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
        subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', 'hy.o', '--static', '--allow-multiple-definition', '-o', str(obj)], cwd=d, check=True, timeout=30)
        linked = hashlib.sha256(obj.read_bytes()).hexdigest()
        rows.append(dict(name=name, vdir=vdir, total_bytes=sum(map(len, sections)), digest=digest, linked=linked))

assert len({r['digest'] for r in rows}) == 3, 'All 3 variants must generate distinct machine code!'
print(json.dumps(dict(stage='ablation2_build', rows=rows)))
'''

r = subprocess.run(ssh + ['python3 -'], input=BUILD_CODE, capture_output=True, text=True, timeout=420)
assert r.returncode == 0, r.stderr[-600:]
built = json.loads(r.stdout.splitlines()[-1])
assert built['stage'] == 'ablation2_build'
by_name = {x['name']: x for x in built['rows']}
print(json.dumps(dict(stage='ablation2_build', rows=[{k: (v[:16] if k in ('digest', 'linked') else v) for k, v in x.items()} for x in built['rows']])), flush=True)

def decode_detail(x):
    if not (x >> 63):
        return dict(raw=x)
    code = x & 0xff
    if code == 0xff:
        return dict(
            kind='CQ_TIMEOUT',
            r0=(x >> 62) & 1,
            r1=(x >> 61) & 1,
            r2=(x >> 60) & 1,
            sq_ok=(x >> 59) & 1,
            pending=(x >> 55) & 0xf,
            rang_diff=(x >> 51) & 0xf,
            front_diff=(x >> 47) & 0xf,
            had_nonseq=(x >> 46) & 1,
            sq_tail=(x >> 32) & 0x3fff,
            cq_slot=(x >> 18) & 0x3fff,
            prev_entry_lo10=(x >> 8) & 0x3ff,
        )
    if code == 0xfe:
        return dict(
            kind='CQ_INVALID',
            r0=(x >> 62) & 1,
            tail_idx=(x >> 48) & 0x3fff,
            curr_entry=(x >> 34) & 0x3fff,
            prev_entry=(x >> 20) & 0x3fff,
            rang_diff=(x >> 16) & 0xf,
            front_diff=(x >> 12) & 0xf,
            rem=(x >> 8) & 0xf,
        )
    if code == 0xfd:
        return dict(
            kind='HEAD_MISMATCH',
            exp_head=(x >> 48) & 0x3fff,
            rang_head=(x >> 34) & 0x3fff,
            frontier=(x >> 20) & 0x3fff,
            tail_lo12=(x >> 8) & 0xfff,
        )
    if code == 0xfc:
        return dict(
            kind='CQE_NONSEQ',
            tail_idx=(x >> 48) & 0x3fff,
            curr_entry=(x >> 34) & 0x3fff,
            prev_entry=(x >> 20) & 0x3fff,
            completed_bb=(x >> 12) & 0xff,
            rem=(x >> 8) & 0xf,
        )
    return dict(kind='OTHER', code=code, raw=hex(x))

from job447a_health import health
before = health()

schedule = [
    ('j447-cqx2-obs-0', 'v0_obs', 400),
    ('j447-cqx2-stdsb-0', 'v3_stdsb', 400),
    ('j447-cqx2-strb-0', 'v4_strb', 400),
    ('j447-cqx2-stdsb-1', 'v3_stdsb', 400),
    ('j447-cqx2-strb-1', 'v4_strb', 400),
    ('j447-cqx2-obs-1', 'v0_obs', 400),
    ('j447-cqx2-stdsb-2', 'v3_stdsb', 400),
    ('j447-cqx2-strb-2', 'v4_strb', 400),
]

for tag, vname, iters in schedule:
    info = by_name[vname]
    v, rc = call(tag, dict(
        action='run_smoke',
        operator_mode='hybrid',
        weights=[7, 6, 2],
        variant_dir=info['vdir'],
        linked=info['linked'],
        watch_occupancy=True,
        peer_bytes=134217728,
        checks=8,
        warmup=10,
        iterations=iters,
        batches=1,
        run_seconds=180,
        chunk_kib=2048,
        payload_batch=4,
        require_device_status=True,
        timeout=260,
    ))
    if not v or 'ranks' not in v:
        raise RuntimeError(tag + ': ' + (str(v)[:600] if v else 'No structured result'))
    assert v['revision'] == revision and len(v['ranks']) == 8
    decoded = [decode_detail(int(raw)) for raw in re.findall(r'detail=(\d+)', json.dumps(v['errors']))[:4]]
    samples = v.get('occupancy_samples', [])
    rates = [round(y['remote_payload_GBps'], 2) for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
    print(json.dumps(dict(
        case=tag,
        variant=vname,
        iters=iters,
        status=v['status'],
        validated=sum(x['validated'] for x in v['ranks']),
        rate_min=min(rates) if rates else None,
        rate_max=max(rates) if rates else None,
        foreign=sorted({p['device'] for x in samples for p in x.get('processes', []) if not p['owned']}),
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+', json.dumps(v['errors']))[:3],
        decoded=decoded,
    )), flush=True)
    state, rc2 = call(tag + '-after', dict(action='inspect_device_availability', timeout=45))
    assert not rc2 and state['idle_device_count'] == 8 and not state['processes']

after = health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters',
    matched=len(both),
    missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
