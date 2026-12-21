# Copyright (c) 2026 TileXR Project.
# 单变量对照验证 8P 混合通信 CQ 异常：基线遥测 / 门铃前 dsb(DSB_DDR) / 仅末包 CQE。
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

SNAPSHOT_FN = r"""
__aicore__ inline bool ReadCqeReady(__gm__ uint32_t *cqeWords, uint32_t expectedCqOwner,
    uint32_t &outEntry, uint32_t &outStatus)
{
    const uint32_t f = ld_dev(cqeWords, 0);
    const uint32_t idx = ld_dev(cqeWords + 1, 0) & 0xffffU;
    outEntry = idx;
    outStatus = (f >> 16) & 0xffffU;
    return ((f >> 2) & 1U) == expectedCqOwner;
}

__aicore__ inline uint64_t FailureSnapshot(const KernelContext &ctx, uint32_t peer, uint32_t qp,
    uint32_t frontier, uint32_t result, uint64_t pollBegin)
{
    const uint64_t pollCyc = static_cast<uint64_t>(AscendC::GetSystemCycle()) - pollBegin;
    auto sq = TileXR::UDMAGetWQCtx(ctx.profileInfo, peer, qp);
    auto cq = TileXR::UDMAGetSCQCtx(ctx.profileInfo, peer, qp);
    const uint32_t tail = ld_dev(reinterpret_cast<__gm__ uint32_t *>(sq->tailAddr), 0);
    const uint32_t ci = ld_dev(reinterpret_cast<__gm__ uint32_t *>(cq->tailAddr), 0);
    const uint32_t slot = ci % TileXR::TILEXR_UDMA_CQ_DEPTH;
    auto cqeWords = reinterpret_cast<__gm__ uint32_t *>(cq->bufAddr + (uint64_t(slot) << cq->baseBkShift));
    const uint32_t expectedCqOwner = ((ci / TileXR::TILEXR_UDMA_CQ_DEPTH) & 1U) == 0U ? 1U : 0U;
    uint32_t entry0 = 0U, st0 = 0U;
    const uint32_t r0 = ReadCqeReady(cqeWords, expectedCqOwner, entry0, st0) ? 1U : 0U;
    if (result != TileXR::TILEXR_UDMA_STATUS_CQ_TIMEOUT) {
        const uint32_t tag = result == TileXR::TILEXR_UDMA_STATUS_INVALID ? 0xFEU : (result & 0xFFU);
        return (1ULL << 63) | (uint64_t(r0) << 62) | (uint64_t(slot & 0x3fffU) << 48) |
            (uint64_t(entry0 & 0xffffU) << 32) | (uint64_t(tail & 0xffffU) << 16) |
            (uint64_t((frontier - tail) & 0xffU) << 8) | tag;
    }
    const uint32_t lastIdx = frontier - 1U;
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
        st_dev(frontier, reinterpret_cast<__gm__ uint32_t *>(sq->dbAddr), 0);
        const uint64_t tStart = static_cast<uint64_t>(AscendC::GetSystemCycle());
        while (static_cast<uint64_t>(AscendC::GetSystemCycle()) - tStart < 10000000ULL) {
            if (ReadCqeReady(cqeWords, expectedCqOwner, entry2, st2)) { r2 = 1U; break; }
        }
    }
    const uint32_t pollShift = (pollCyc >> 14) > 4095ULL ? 4095U : static_cast<uint32_t>(pollCyc >> 14);
    const uint32_t errByte = r1 ? (st1 & 0x7fU) : (r2 ? (st2 & 0x7fU) : 0U);
    return (1ULL << 63) | (uint64_t(r0) << 62) | (uint64_t(r1) << 61) |
        (uint64_t(r2) << 60) | (uint64_t(sqOk) << 59) |
        (uint64_t((frontier - tail) & 0xfU) << 55) |
        (uint64_t(pollShift & 0xfffU) << 43) |
        (uint64_t(tail & 0x3fffU) << 29) |
        (uint64_t(slot & 0x3fffU) << 15) |
        (uint64_t(errByte & 0x7fU) << 8) | 0xFFULL;
}
"""

def patch_kernel(text, single_cqe):
    anchor = "__aicore__ inline bool Send(const KernelContext &ctx, uint32_t core, uint32_t config,"
    assert anchor in text
    text = text.replace(anchor, SNAPSHOT_FN + "\n" + anchor, 1)
    old_q = """        const uint32_t frontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, frontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, result); return false;
        }"""
    new_q = """        const uint32_t frontier = TileXR::UDMAProfileCompletionFrontier(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp);
        const uint64_t pollBegin = static_cast<uint64_t>(AscendC::GetSystemCycle());
        result = TileXR::UDMAProfileQuietStatusOnQpUntil(ctx.comm, ctx.profileInfo, ctx.registry, peer, qp, frontier);
        if (result != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
            const uint64_t detail = FailureSnapshot(ctx, peer, qp, frontier, result, pollBegin);
            RecordStatus(ctx.status, core, kStatusQuietFailed, lane, peer, detail); return false;
        }"""
    assert old_q in text
    text = text.replace(old_q, new_q, 1)
    if single_cqe:
        old_flag = "                bytes, TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION);"
        assert old_flag in text
        text = text.replace(old_flag, "                bytes, 0U);", 1)
    return text

def patch_api(text, add_dsb, single_cqe):
    if add_dsb:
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
    if single_cqe:
        old_v = """    if ((sqeFlag & TILEXR_UDMA_SQE_FLAG_COMPLETION) == 0U) {
        return TILEXR_UDMA_STATUS_INVALID;
    }"""
        assert old_v in text
        text = text.replace(old_v, "    (void)sqeFlag;", 1)
        old_raw = """        byteCount > 0xFFFFFFFFULL ||
        (sqeFlag & TILEXR_UDMA_SQE_FLAG_COMPLETION) == 0U) {"""
        assert old_raw in text
        text = text.replace(old_raw, "        byteCount > 0xFFFFFFFFULL) {", 1)
    return text

cann = Path('/usr/local/Ascend/ascend-toolkit/latest')
linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

variants = [
    ('v0_diag', False, False, 'cq-exp-v1-base'),
    ('v1_dsb', True, False, 'cq-exp-v1-dsb'),
    ('v2_1cqe', False, True, 'cq-exp-v1-1cqe'),
]
rows = []
for name, add_dsb, single_cqe, vdir in variants:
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
        kfile.write_text(patch_kernel(kfile.read_text(encoding='utf-8'), single_cqe), encoding='utf-8')
        afile.write_text(patch_api(afile.read_text(encoding='utf-8'), add_dsb, single_cqe), encoding='utf-8')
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
print(json.dumps(dict(stage='ablation_build', rows=rows)))
'''

r = subprocess.run(ssh + ['python3 -'], input=BUILD_CODE, capture_output=True, text=True, timeout=420)
assert r.returncode == 0, r.stderr[-600:]
built = json.loads(r.stdout.splitlines()[-1])
assert built['stage'] == 'ablation_build'
by_name = {x['name']: x for x in built['rows']}
print(json.dumps(dict(stage='ablation_build', rows=[{k: (v[:16] if k in ('digest', 'linked') else v) for k, v in x.items()} for x in built['rows']])), flush=True)

def decode_detail(x):
    if not (x >> 63):
        return dict(raw=x)
    code = x & 0xff
    if code == 0xff:
        return dict(
            code=255,
            r0=(x >> 62) & 1,
            r1=(x >> 61) & 1,
            r2=(x >> 60) & 1,
            sq_ok=(x >> 59) & 1,
            pending=(x >> 55) & 0xf,
            poll_shift=(x >> 43) & 0xfff,
            poll_cyc_approx=((x >> 43) & 0xfff) << 14,
            sq_tail=(x >> 29) & 0x3fff,
            cq_slot=(x >> 15) & 0x3fff,
            cqe_st=(x >> 8) & 0x7f,
        )
    return dict(
        code=code,
        r0=(x >> 62) & 1,
        cq_slot=(x >> 48) & 0x3fff,
        entry=(x >> 32) & 0xffff,
        sq_tail=(x >> 16) & 0xffff,
        pending=(x >> 8) & 0xff,
    )

from job447a_health import health
before = health()

schedule = [
    ('j447-cqx1-base-0', 'v0_diag'),
    ('j447-cqx1-dsb-0', 'v1_dsb'),
    ('j447-cqx1-1cqe-0', 'v2_1cqe'),
    ('j447-cqx1-1cqe-1', 'v2_1cqe'),
    ('j447-cqx1-dsb-1', 'v1_dsb'),
    ('j447-cqx1-base-1', 'v0_diag'),
]

for tag, vname in schedule:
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
        iterations=400,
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
