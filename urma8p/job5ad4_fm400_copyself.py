# Copyright (c) 2026 TileXR Project.
# 在服务器 2（作业 5ad4b6f3，已有 566d8936 洁净构建）隔离目录 sprint400_cs 中对照不同 CopySelf 实现
# （AIV UB 搬运 vs 细粒度错峰 SDMA vs 8-AIV 分片 UB 搬运），全部保持 100% 真实 128 MiB CopySelf 与 8/8 校验。
import json, subprocess
from pathlib import Path

JOB_ID = '5ad4b6f3-7694-4c40-84f1-55959309c9fe'
KEY = Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert KEY.is_file()
SSH = [
    'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
    '-i', str(KEY), '-p', '30151',
    'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',
]
local = Path('D:/work/TileXR-results') / JOB_ID / 'fm400-copyself-1'
local.mkdir(parents=True, exist_ok=True)

REMOTE = r'''import hashlib, json, os, platform, re, shutil, subprocess, tempfile
from pathlib import Path

assert platform.node() == 'hyperinstance-x5zzr-00003'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'b96dcddc-76fa-4b23-9c4b-add520c7cebc'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
root = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-zc-566d8936-h2')
src_base = root / 'source'
bld = root / 'build'
binary = bld / 'tests/collectives/test_urma_fullmesh8'
lib_orig = bld / 'src/collectives/libtilexr-collectives.so'
assert binary.is_file() and lib_orig.is_file()

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8

assert_idle()

work = root / 'sprint400_cs'
if work.exists(): shutil.rmtree(work)
work.mkdir()

linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 -DTILEXR_GROUPED_KERNEL_VARIANT_FULLMESH8=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

send_h_orig = (src_base / 'src/collectives/kernels/alltoall_8p_send.h').read_text()
fm_h_orig = (src_base / 'src/collectives/kernels/alltoall_fullmesh8_impl.h').read_text()
a5_orig = (src_base / 'src/collectives/kernels/tilexr_alltoall_a5_kernel.cpp').read_text()

# All variants use COMPLETION (0x20, no STRONG_ORDER) on direct 1-path Fullmesh payload WQEs.
send_nostrong = send_h_orig.replace(
    'const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION : 0U;',
    'const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION : 0U;',
    1
)
assert send_nostrong != send_h_orig

old_self_block = """        if (peer == ctx.rank) {
            if (ctx.firstInvocation && !TileXR::SDMAPrewarmSqPages(ctx.comm, 8U, ipc)) {
                RecordStatus(ctx.status, core, kStatusSdmaPrewarmFailed, 0U, peer, 0U);
                return false;
            }
            const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.bytesPerPeer, peer);
            if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {
                RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                return false;
            }
            return true;
        }"""
assert old_self_block in fm_h_orig

# Helper to add a 128 KiB copyBuf in tilexr_alltoall_a5_kernel.cpp and pass copyLocal to ReceiveFullmesh8
a5_with_copybuf = a5_orig.replace(
    '    pipe.InitBuffer(ipcBuf, kIpcBufferBytes);\n    auto wqeLocal = wqeBuf.Get<uint8_t>();\n    auto ipcLocal = ipcBuf.Get<uint8_t>();',
    '    pipe.InitBuffer(ipcBuf, kIpcBufferBytes);\n    AscendC::TBuf<AscendC::TPosition::VECCALC> copyBuf;\n    pipe.InitBuffer(copyBuf, 131072U);\n    auto wqeLocal = wqeBuf.Get<uint8_t>();\n    auto ipcLocal = ipcBuf.Get<uint8_t>();\n    auto copyLocal = copyBuf.Get<uint8_t>();',
    1
).replace(
    'ReceiveFullmesh8(ctx, core, reservedProfiling, ipcLocal);',
    'ReceiveFullmesh8(ctx, core, reservedProfiling, ipcLocal, copyLocal);',
    1
)
assert a5_with_copybuf != a5_orig

aiv_copy_helper = """__aicore__ inline void AivCopyRange(__gm__ uint8_t *dstBase, __gm__ uint8_t *srcBase,
    uint64_t beginOff, uint64_t endOff, AscendC::LocalTensor<uint8_t> copyBuf,
    uint32_t tileBytes, uint64_t paceCycles)
{
    if (beginOff >= endOff) return;
    AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    uint32_t slot = 0U;
    for (uint64_t off = beginOff; off < endOff; off += tileBytes) {
        const uint32_t len = (endOff - off) < tileBytes ?
            static_cast<uint32_t>(endOff - off) : tileBytes;
        auto ub = copyBuf[slot * tileBytes];
        AscendC::GlobalTensor<uint8_t> srcGm;
        AscendC::GlobalTensor<uint8_t> dstGm;
        srcGm.SetGlobalBuffer(srcBase + off, len);
        dstGm.SetGlobalBuffer(dstBase + off, len);
        const AscendC::DataCopyExtParams cp {1U, len, 0U, 0U, 0U};
        const AscendC::DataCopyPadExtParams<uint8_t> pad {false, 0U, 0U, 0U};
        if (slot == 0U) {
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
            AscendC::DataCopyPad(ub, srcGm, cp, pad);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::DataCopyPad(dstGm, ub, cp);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
        } else {
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
            AscendC::DataCopyPad(ub, srcGm, cp, pad);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
            AscendC::DataCopyPad(dstGm, ub, cp);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
        }
        slot ^= 1U;
        if (paceCycles != 0U) {
            const uint64_t tEnd = static_cast<uint64_t>(AscendC::GetSystemCycle()) + paceCycles;
            while (static_cast<uint64_t>(AscendC::GetSystemCycle()) < tEnd) {}
        }
    }
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    pipe_barrier(PIPE_ALL);
}

__aicore__ inline bool ReceiveFullmesh8(const KernelContext &ctx, uint32_t core,
    uint32_t config, AscendC::LocalTensor<uint8_t> ipc, AscendC::LocalTensor<uint8_t> copyBuf)"""

fm_aiv_base = fm_h_orig.replace(
    '__aicore__ inline bool ReceiveFullmesh8(const KernelContext &ctx, uint32_t core,\n    uint32_t config, AscendC::LocalTensor<uint8_t> ipc)',
    aiv_copy_helper,
    1
)
assert fm_aiv_base != fm_h_orig

# V1: 1-AIV UB double-buffered 2x64KiB (no SDMA, no pacing)
fm_aiv_1core_64k = fm_aiv_base.replace(old_self_block, """        if (peer == ctx.rank) {
            AivCopyRange(ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                0U, ctx.bytesPerPeer, copyBuf, 65536U, 0U);
            return true;
        }""", 1)

# V2: 1-AIV UB double-buffered 2x64KiB with gentle pacing (500 cycles/64KiB -> ~1ms pacing across 2048 tiles)
fm_aiv_1core_paced = fm_aiv_base.replace(old_self_block, """        if (peer == ctx.rank) {
            AivCopyRange(ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                0U, ctx.bytesPerPeer, copyBuf, 65536U, 500U);
            return true;
        }""", 1)

# V3: 8-AIV split-self UB 2x64KiB (each receiver AIV publishes enter first, then copies 1/8 of self slice, then waits laneReady!)
old_zc_recv = old_self_block + """
        PublishIpcToken(RemoteIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes),
            uint64_t(ctx.magic), ipc);
        uint64_t observed = 0U;
        if (!WaitIpcToken(LocalIpc(ctx, peer, TileXR8PSend::kLaneReadyBaseOffset),
                uint64_t(ctx.magic), ctx.waitIterations, ipc, observed, ctx.status)) {
            RecordStatus(ctx.status, core, kStatusReadyTimeout, 0U, peer, observed);
            return false;
        }
        return true;"""
assert old_zc_recv in fm_aiv_base

fm_aiv_8core = fm_aiv_base.replace(old_zc_recv, """        if (peer != ctx.rank) {
            PublishIpcToken(RemoteIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes),
                uint64_t(ctx.magic), ipc);
        }
        const uint64_t selfBegin = (ctx.bytesPerPeer * uint64_t(peer)) / 8U;
        const uint64_t selfEnd = (ctx.bytesPerPeer * uint64_t(peer + 1U)) / 8U;
        AivCopyRange(ctx.output + uint64_t(ctx.rank) * ctx.bytesPerPeer,
            ctx.input + uint64_t(ctx.rank) * ctx.bytesPerPeer,
            selfBegin, selfEnd, copyBuf, 65536U, 0U);
        if (peer == ctx.rank) {
            return true;
        }
        uint64_t observed = 0U;
        if (!WaitIpcToken(LocalIpc(ctx, peer, TileXR8PSend::kLaneReadyBaseOffset),
                uint64_t(ctx.magic), ctx.waitIterations, ipc, observed, ctx.status)) {
            RecordStatus(ctx.status, core, kStatusReadyTimeout, 0U, peer, observed);
            return false;
        }
        return true;""", 1)

# V4: 8-AIV split-self UB 2x64KiB paced (staggered start + 4000 cycles/64KiB so only ~10 GB/s/core HBM!)
fm_aiv_8core_paced = fm_aiv_base.replace(old_zc_recv, """        if (peer != ctx.rank) {
            PublishIpcToken(RemoteIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes),
                uint64_t(ctx.magic), ipc);
        }
        const uint64_t selfBegin = (ctx.bytesPerPeer * uint64_t(peer)) / 8U;
        const uint64_t selfEnd = (ctx.bytesPerPeer * uint64_t(peer + 1U)) / 8U;
        AivCopyRange(ctx.output + uint64_t(ctx.rank) * ctx.bytesPerPeer,
            ctx.input + uint64_t(ctx.rank) * ctx.bytesPerPeer,
            selfBegin, selfEnd, copyBuf, 65536U, 4000U);
        if (peer == ctx.rank) {
            return true;
        }
        uint64_t observed = 0U;
        if (!WaitIpcToken(LocalIpc(ctx, peer, TileXR8PSend::kLaneReadyBaseOffset),
                uint64_t(ctx.magic), ctx.waitIterations, ipc, observed, ctx.status)) {
            RecordStatus(ctx.status, core, kStatusReadyTimeout, 0U, peer, observed);
            return false;
        }
        return true;""", 1)

# V5..V7: Fine-grained paced SDMA (1 MiB, 512 KiB, 256 KiB)
def make_sdma_paced(step_bytes, wait_cycles):
    blk = f"""        if (peer == ctx.rank) {{
            if (ctx.firstInvocation && !TileXR::SDMAPrewarmSqPages(ctx.comm, 8U, ipc)) {{
                RecordStatus(ctx.status, core, kStatusSdmaPrewarmFailed, 0U, peer, 0U);
                return false;
            }}
            const uint64_t stepBytes = {step_bytes}ULL;
            for (uint64_t off = 0U; off < ctx.bytesPerPeer; off += stepBytes) {{
                const uint64_t tWait = static_cast<uint64_t>(AscendC::GetSystemCycle()) + {wait_cycles}ULL;
                while (static_cast<uint64_t>(AscendC::GetSystemCycle()) < tWait) {{}}
                const uint64_t bytes = (ctx.bytesPerPeer - off) < stepBytes ? (ctx.bytesPerPeer - off) : stepBytes;
                const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                    ctx.output + uint64_t(peer) * ctx.bytesPerPeer + off,
                    ctx.input + uint64_t(peer) * ctx.bytesPerPeer + off,
                    bytes, peer);
                if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {{
                    RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                    return false;
                }}
            }}
            return true;
        }}"""
    return fm_h_orig.replace(old_self_block, blk, 1)

variants = [
    ('v_aiv1_64k', a5_with_copybuf, fm_aiv_1core_64k),
    ('v_aiv1_paced', a5_with_copybuf, fm_aiv_1core_paced),
    ('v_aiv8_64k', a5_with_copybuf, fm_aiv_8core),
    ('v_aiv8_paced', a5_with_copybuf, fm_aiv_8core_paced),
    ('v_sdma_1m', a5_orig, make_sdma_paced(1048576, 15000)),
    ('v_sdma_512k', a5_orig, make_sdma_paced(524288, 7500)),
    ('v_sdma_256k', a5_orig, make_sdma_paced(262144, 3700)),
]

vdirs = {}
with tempfile.TemporaryDirectory() as d:
    td = Path(d)
    k_copy = td / 'kernels'
    shutil.copytree(src_base / 'src/collectives/kernels', k_copy)
    (k_copy / 'alltoall_8p_send.h').write_text(send_nostrong)
    opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src_base/'3rdparty', src_base/'include', k_copy]]
    for name, a5_txt, fh_txt in variants:
        (k_copy / 'tilexr_alltoall_a5_kernel.cpp').write_text(a5_txt)
        (k_copy / 'alltoall_fullmesh8_impl.h').write_text(fh_txt)
        raw_o = td / (name + '.o')
        cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(k_copy / 'tilexr_alltoall_a5_kernel.cpp'), '-o', str(raw_o)]
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, name + ': ' + r.stderr[-500:]
        vdir = work / name
        vdir.mkdir()
        out_o = vdir / 'tilexr_alltoall_urma_fullmesh8_kernel.o'
        r2 = subprocess.run([str(linker), '-r', '-o', str(out_o), str(raw_o)], capture_output=True, text=True, timeout=30)
        assert r2.returncode == 0, r2.stderr[-300:]
        shutil.copy2(lib_orig, vdir / 'libtilexr-collectives.so')
        vdirs[name] = vdir

print(json.dumps({'stage': 'cs_build', 'count': len(vdirs)}), flush=True)

def run_case(case_name, vname, chunk_kb, batch, iters):
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = f'{vdirs[vname]}:{cann}/lib64:{cann}/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:' + env.get('LD_LIBRARY_PATH', '')
    env['TILEXR_8P_ZERO_COPY'] = '1'
    env['TILEXR_FULLMESH8_CHUNK_KB'] = str(chunk_kb)
    env['TILEXR_FULLMESH8_BATCH'] = str(batch)
    env['TILEXR_FULLMESH8_ITERS'] = str(iters)
    cmd = ['/usr/local/openmpi/bin/mpirun', '--allow-run-as-root', '--oversubscribe', '--bind-to', 'none', '-np', '8', str(binary)]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=240)
    out = r.stdout + '\n' + r.stderr
    vals, us_l, rem_l, alg_l = [], [], [], []
    for line in out.splitlines():
        if 'TILEXR_FULLMESH8_RESULT' in line:
            m = re.search(r'validated=(\w+)', line)
            if m and m.group(1) == 'true': vals.append(1)
            m = re.search(r'us=([0-9.]+)', line)
            if m: us_l.append(float(m.group(1)))
            m = re.search(r'remote_GBps=([0-9.]+)', line)
            if m: rem_l.append(float(m.group(1)))
            m = re.search(r'alg_GBps=([0-9.]+)', line)
            if m: alg_l.append(float(m.group(1)))
    errs = [ln.strip() for ln in out.splitlines() if 'FAIL' in ln or 'ERROR' in ln][:4]
    rec = {
        'stage': 'cs', 'case': case_name, 'v': vname, 'ck': chunk_kb, 'bt': batch,
        'val': len(vals),
        'us': round(sum(us_l)/len(us_l), 1) if us_l else None,
        'rem': round(min(rem_l), 2) if rem_l else None,
        'alg': round(min(alg_l), 2) if alg_l else None,
        'err': errs,
    }
    print(json.dumps(rec), flush=True)
    return rec

cases = [
    ('cs1-aiv1-64k', 'v_aiv1_64k', 8192, 2, 400),
    ('cs2-aiv1-paced', 'v_aiv1_paced', 8192, 2, 400),
    ('cs3-aiv8-64k', 'v_aiv8_64k', 8192, 2, 400),
    ('cs4-aiv8-paced', 'v_aiv8_paced', 8192, 2, 400),
    ('cs5-sdma-1m', 'v_sdma_1m', 8192, 2, 400),
    ('cs6-sdma-512k', 'v_sdma_512k', 8192, 2, 400),
    ('cs7-sdma-256k', 'v_sdma_256k', 8192, 2, 400),
    ('cs8-aiv8-4m-b4', 'v_aiv8_64k', 4096, 4, 400),
]
for args in cases:
    run_case(*args)

assert_idle()
'''

r = subprocess.run(SSH + ['python3', '-'], input=REMOTE, capture_output=True, text=True, timeout=900)
(local / 'stdout.txt').write_text(r.stdout, encoding='utf-8')
(local / 'stderr.txt').write_text(r.stderr, encoding='utf-8')
assert r.returncode == 0, r.stderr[-700:]
for ln in r.stdout.splitlines():
    if ln.startswith('{'):
        print(ln)
