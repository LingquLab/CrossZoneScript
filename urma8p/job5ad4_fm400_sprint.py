# Copyright (c) 2026 TileXR Project.
# 在服务器 2（作业 5ad4b6f3，已有 566d8936 洁净构建）隔离目录 sprint400 中做单变量微调，
# 拆解并冲刺纯 Fullmesh Zero-Copy（392.0 GB/s, 2739.3 us）距 400 GB/s（~2684 us）的最后 50 us。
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
local = Path('D:/work/TileXR-results') / JOB_ID / 'fm400-sprint-1'
local.mkdir(parents=True, exist_ok=True)

REMOTE = r'''import concurrent.futures, hashlib, json, os, platform, re, shutil, socket, subprocess, tempfile, time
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

work = root / 'sprint400'
if work.exists(): shutil.rmtree(work)
work.mkdir()

linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 -DTILEXR_GROUPED_KERNEL_VARIANT_FULLMESH8=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

send_h_orig = (src_base / 'src/collectives/kernels/alltoall_8p_send.h').read_text()
fm_h_orig = (src_base / 'src/collectives/kernels/alltoall_fullmesh8_impl.h').read_text()

# Variant 1: v_nostrong - remove STRONG_ORDER on payload WQEs (use COMPLETION 0x20 on batch end only)
send_nostrong = send_h_orig.replace(
    'const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION : 0U;',
    'const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION : 0U;',
    1
)
assert send_nostrong != send_h_orig

# Variant 2: v_allcqe_nostrong - every payload WQE uses COMPLETION (0x20, NO STRONG_ORDER), matching bw4_nocopy!
send_allcqe_nostrong = send_h_orig.replace(
    'const uint32_t sqeFlag = lastInBatch ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION : 0U;',
    'const uint32_t sqeFlag = TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION;',
    1
).replace(
    'if (lastInBatch) {\n                wqeCnt += 1U;\n            }',
    'wqeCnt += 1U;',
    1
)
assert send_allcqe_nostrong != send_h_orig

# Variant 3: v_self_paced - v_nostrong + pace CopySelf in 16x8MiB chunks delayed after t=0 (100% real CopySelf every round!)
old_self = """            const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.bytesPerPeer, peer);
            if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {
                RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                return false;
            }"""
paced_self = """            const uint64_t stepBytes = 8ULL * 1024ULL * 1024ULL;
            for (uint64_t off = 0U; off < ctx.bytesPerPeer; off += stepBytes) {
                const uint64_t tWait = static_cast<uint64_t>(AscendC::GetSystemCycle()) + 120000ULL;
                while (static_cast<uint64_t>(AscendC::GetSystemCycle()) < tWait) {}
                const uint64_t bytes = (ctx.bytesPerPeer - off) < stepBytes ? (ctx.bytesPerPeer - off) : stepBytes;
                const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                    ctx.output + uint64_t(peer) * ctx.bytesPerPeer + off,
                    ctx.input + uint64_t(peer) * ctx.bytesPerPeer + off,
                    bytes, peer);
                if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {
                    RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                    return false;
                }
            }"""
assert old_self in fm_h_orig
fm_self_paced = fm_h_orig.replace(old_self, paced_self, 1)

# Variant 4: v_diag_skip_mid_self (DIAGNOSTIC ONLY) - skip CopySelf on middle timed rounds to measure exact CopySelf interference!
skip_mid_self = """            if (ctx.magic <= 18 || ctx.magic >= 418) {
                const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                    ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                    ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                    ctx.bytesPerPeer, peer);
                if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {
                    RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                    return false;
                }
            }"""
fm_skip_mid_self = fm_h_orig.replace(old_self, skip_mid_self, 1)

# Variant 5: v_no_enter_diag (DIAGNOSTIC ONLY) - remove enter IPC barrier (keeps laneReady IPC) to isolate enter IPC cost!
old_enter_wait = """        uint64_t observed = 0U;
        if (!WaitIpcToken(LocalIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes),
                uint64_t(ctx.magic), ctx.waitIterations, ipc, observed, ctx.status)) {
            RecordStatus(ctx.status, core, kStatusCreditTimeout, 0U, peer, observed);
            return false;
        }"""
old_enter_pub = """        PublishIpcToken(RemoteIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes),
            uint64_t(ctx.magic), ipc);"""
assert old_enter_wait in fm_h_orig and old_enter_pub in fm_h_orig
fm_no_enter = fm_h_orig.replace(old_enter_wait, '        // diag skip enter wait', 1).replace(old_enter_pub, '        // diag skip enter pub', 1)

# Variant 6: v_self_end_wait - delay CopySelf to start at t = +400 us (still 100% overlapped, avoids t=0 startup!)
delayed_self = """            const uint64_t tWait = static_cast<uint64_t>(AscendC::GetSystemCycle()) + 400000ULL;
            while (static_cast<uint64_t>(AscendC::GetSystemCycle()) < tWait) {}
            const uint64_t selfEvent = TileXR::SDMACopyNbi(ctx.comm,
                ctx.output + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.input + uint64_t(peer) * ctx.bytesPerPeer,
                ctx.bytesPerPeer, peer);
            if (selfEvent == 0U || !TileXR::SDMAWait(ctx.comm, selfEvent, peer)) {
                RecordStatus(ctx.status, core, kStatusSdmaFailed, 0U, peer, selfEvent);
                return false;
            }"""
fm_self_delayed = fm_h_orig.replace(old_self, delayed_self, 1)

# Variant 7: v_fast_ipc_lddev - use ld_dev / st_dev for IPC enter/laneReady instead of DataCopyPad (MTE2/MTE3)!
# Wait: test whether ld_dev/st_dev works on creditMems IPC memory!
old_wait_ipc = 'WaitIpcToken(LocalIpc(ctx, peer, TileXR8PSend::kEnterOffsetBytes)'
# Keep clean separate variants first!

variants = [
    ('v_nostrong', send_nostrong, fm_h_orig),
    ('v_allcqe_nostrong', send_allcqe_nostrong, fm_h_orig),
    ('v_self_paced', send_nostrong, fm_self_paced),
    ('v_self_delayed', send_nostrong, fm_self_delayed),
    ('v_diag_skip_self', send_nostrong, fm_skip_mid_self),
    ('v_diag_no_enter', send_nostrong, fm_no_enter),
]

vdirs = {'v_base': bld / 'src/collectives'}
with tempfile.TemporaryDirectory() as d:
    td = Path(d)
    k_copy = td / 'kernels'
    shutil.copytree(src_base / 'src/collectives/kernels', k_copy)
    opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src_base/'3rdparty', src_base/'include', k_copy]]
    for name, sh_txt, fh_txt in variants:
        (k_copy / 'alltoall_8p_send.h').write_text(sh_txt)
        (k_copy / 'alltoall_fullmesh8_impl.h').write_text(fh_txt)
        raw_o = td / (name + '.o')
        cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(k_copy / 'tilexr_alltoall_a5_kernel.cpp'), '-o', str(raw_o)]
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, name + ': ' + r.stderr[-400:]
        vd = work / name
        (vd / 'tilexr/kernels').mkdir(parents=True)
        shutil.copyfile(lib_orig, vd / lib_orig.name)
        out_o = vd / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh8_kernel.o'
        subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', str(raw_o), '--static', '--allow-multiple-definition', '-o', str(out_o)], cwd=d, check=True, timeout=30)
        vdirs[name] = vd
print(json.dumps(dict(stage='sprint_build', count=len(vdirs))), flush=True)

def run_fm(tag, vname, ck, bt, iters=400):
    assert_idle()
    vd = vdirs[vname]
    rdir = work / ('run-' + tag)
    rdir.mkdir()
    env = dict(os.environ)
    libs = [vd, bld / 'src/comm', bld / 'src/diagnostics',
            cann / 'lib64', cann / 'aarch64-linux/lib64',
            Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH'] = ':'.join(str(p) for p in libs) + ':' + env.get('LD_LIBRARY_PATH', '')
    env['LD_PRELOAD'] = str(vd / lib_orig.name)
    probe = subprocess.run(['/lib/ld-linux-aarch64.so.1', '--list', str(binary)], env=env, text=True, capture_output=True, timeout=15)
    matches = [ln.strip().split(' (')[0].split('=>')[-1].strip() for ln in probe.stdout.splitlines() if 'libtilexr-collectives.so' in ln]
    assert probe.returncode == 0 and matches == [str(vd / lib_orig.name)], matches
    with socket.socket() as s: s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
        TILEXR_8P_ZERO_COPY='1',
        TILEXR_FULLMESH8_CHUNK_KIB=str(ck), TILEXR_FULLMESH8_BATCH=str(bt),
        ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',
        ASCEND_GLOBAL_LOG_LEVEL='3',
        ASCEND_PROCESS_LOG_PATH=str(rdir / 'plog'),
    )
    procs, hs = [], []
    for rk in range(8):
        f = (rdir / f'rank{rk}.log').open('w'); hs.append(f)
        procs.append(subprocess.Popen([str(binary), str(rk), '134217728', '8', '10', str(iters), '1'], env=env, stdout=f, stderr=subprocess.STDOUT))
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=180))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None: q.kill()
            rcs.append(-9)
    for f in hs: f.close()
    recs, errs = [], []
    val = 0
    for rk in range(8):
        hc = hp = hr = False
        for ln in (rdir / f'rank{rk}.log').read_text(errors='replace').splitlines():
            if 'FAIL' in ln and len(errs) < 2: errs.append(ln[:140])
            try: o = json.loads(ln)
            except Exception: continue
            if not isinstance(o, dict): continue
            if o.get('correctness') == 'PASS': hc = True
            if o.get('check') == 'PASS' and o.get('device_status') == 'PASS': hp = True; recs.append(o)
            if o.get('release') == 'PASS': hr = True
        if rcs[rk] == 0 and hc and hp and hr: val += 1
    rems = sorted(round(o['remote_payload_GBps'], 2) for o in recs)
    algs = sorted(round(o['alg_GBps'], 2) for o in recs)
    us_v = [o['mean_us'] for o in recs]
    print(json.dumps(dict(
        stage='sprint', case=tag, v=vname, ck=ck, bt=bt, val=val,
        us=round(sum(us_v)/len(us_v), 1) if us_v else None,
        rem=rems[len(rems)//2] if rems else None,
        alg=algs[len(algs)//2] if algs else None,
        err=errs,
    )), flush=True)
    assert_idle()

# Single-variable sweep!
run_fm('s0-base-2m-b2', 'v_base', 2048, 2)
run_fm('s0-base-8m-b2', 'v_base', 8192, 2)
run_fm('s0-base-32m-b2', 'v_base', 32768, 2)
run_fm('s1-nostrong-2m-b4', 'v_nostrong', 2048, 4)
run_fm('s1-nostrong-8m-b2', 'v_nostrong', 8192, 2)
run_fm('s1-nostrong-8m-b16', 'v_nostrong', 8192, 16)
run_fm('s1-nostrong-32m-b2', 'v_nostrong', 32768, 2)
run_fm('s1-allcqe-2m-b4', 'v_allcqe_nostrong', 2048, 4)
run_fm('s2-self-paced-2m-b4', 'v_self_paced', 2048, 4)
run_fm('s2-self-delayed-8m-b2', 'v_self_delayed', 8192, 2)
run_fm('s3-diag-skip-self', 'v_diag_skip_self', 8192, 2)
run_fm('s4-diag-no-enter', 'v_diag_no_enter', 8192, 2)
'''

r = subprocess.run(SSH + ['python3 -'], input=REMOTE, capture_output=True, text=True, timeout=600)
(local / 'stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'stderr.log').write_text(r.stderr, encoding='utf-8')
for ln in r.stdout.splitlines():
    try:
        o = json.loads(ln)
        if isinstance(o, dict) and o.get('stage') in ('sprint_build', 'sprint'):
            print(json.dumps(o), flush=True)
    except Exception:
        pass
if r.returncode != 0:
    raise RuntimeError('sprint failed: ' + r.stderr[-500:])
