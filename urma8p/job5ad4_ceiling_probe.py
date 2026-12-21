# Copyright (c) 2026 TileXR Project.
# 在服务器 2（作业 5ad4b6f3，复用 709687f3 洁净构建）探测两道硬墙：
# 1) UDie B / Clos6 45.16 GB/s/口上限（大 chunk 2M->32M 与 multiPath=1 / outorderComp=1）；
# 2) UDie A (7 FM + 2 Clos2) ~368 GB/s 上限（在 UDie B 完全空闲时单测 FM+Clos2，区分 UDie A 硅墙 vs 全片 HBM 墙）；
# 3) 15 口混合 [50,42,8] 附近大 chunk 与细粒度权重极限。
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
local = Path('D:/work/TileXR-results') / JOB_ID / 'ceiling-probe-1'
local.mkdir(parents=True, exist_ok=True)

REMOTE = r'''import json, os, platform, shutil, socket, subprocess
from pathlib import Path

assert platform.node() == 'hyperinstance-x5zzr-00003'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'b96dcddc-76fa-4b23-9c4b-add520c7cebc'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
root = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-qp21-709687f3-h2')
src_dir = root / 'source'
bld_dir = root / 'build'
binary = bld_dir / 'tests/collectives/test_urma_fullmesh_clos8'
assert binary.is_file()

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8

assert_idle()

work = root / 'ceiling_probe'
if work.exists(): shutil.rmtree(work)
work.mkdir()

def run_hy(tag, weights, ck, bt, iters=400, comm_dir=None, qp_count=21, six_port=7):
    assert_idle()
    rdir = work / ('run-' + tag)
    rdir.mkdir()
    env = dict(os.environ)
    cdir = comm_dir if comm_dir else (bld_dir / 'src/comm')
    libs = [bld_dir / 'src/collectives', cdir, bld_dir / 'src/diagnostics',
            cann / 'lib64', cann / 'aarch64-linux/lib64',
            Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH'] = ':'.join(str(p) for p in libs) + ':' + env.get('LD_LIBRARY_PATH', '')
    if comm_dir:
        env['LD_PRELOAD'] = str(comm_dir / 'libtile-comm.so')
    with socket.socket() as s: s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT=str(qp_count), TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=str(six_port),
        TILEXR_8P_ZERO_COPY='1',
        TILEXR_HYBRID8_FULLMESH_WEIGHT=str(weights[0]),
        TILEXR_HYBRID8_CLOS6_WEIGHT=str(weights[1]),
        TILEXR_HYBRID8_CLOS2_WEIGHT=str(weights[2]),
        TILEXR_HYBRID8_CHUNK_KIB=str(ck),
        TILEXR_HYBRID8_BATCH=str(bt),
        TILEXR_HYBRID8_WAIT_ITERATIONS='100000000',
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
    recs, errs, val = [], [], 0
    for rk in range(8):
        hc = hp = hr = False
        for ln in (rdir / f'rank{rk}.log').read_text(errors='replace').splitlines():
            if ('FAIL' in ln or 'failed' in ln or 'ERROR' in ln) and len(errs) < 2: errs.append(ln[:140])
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
        stage='probe', case=tag, w=weights, ck=ck, bt=bt, val=val,
        us=round(sum(us_v)/len(us_v), 1) if us_v else None,
        rem=rems[len(rems)//2] if rems else None,
        alg=algs[len(algs)//2] if algs else None,
        err=errs,
    )), flush=True)
    assert_idle()

# Part 1: Clos6 solo ceiling vs WQE chunk size (UDie B only, UDie A idle)
run_hy('p1-c6-2m-b8', [0, 1, 0], 2048, 8)
run_hy('p1-c6-8m-b2', [0, 1, 0], 8192, 2)
run_hy('p1-c6-16m-b2', [0, 1, 0], 16384, 2)
run_hy('p1-c6-32m-b2', [0, 1, 0], 32768, 2)

# Part 2: UDie A solo ceiling (FM + Clos2, UDie B completely idle!)
run_hy('p2-udieA-fm-only', [1, 0, 0], 8192, 2)
run_hy('p2-udieA-c2-only', [0, 0, 1], 8192, 2)
run_hy('p2-udieA-7-0-2', [7, 0, 2], 8192, 2)
run_hy('p2-udieA-50-0-8', [50, 0, 8], 8192, 2)
run_hy('p2-udieA-55-0-8', [55, 0, 8], 8192, 2)
run_hy('p2-udieA-48-0-12', [48, 0, 12], 8192, 2)

# Part 3: 15-port Hybrid chunk size & fine weights around [50, 42, 8]
run_hy('p3-hy-50-42-8-4m-b4', [50, 42, 8], 4096, 4)
run_hy('p3-hy-50-42-8-8m-b2', [50, 42, 8], 8192, 2)
run_hy('p3-hy-50-42-8-16m-b2', [50, 42, 8], 16384, 2)
run_hy('p3-hy-51-41-8-8m-b2', [51, 41, 8], 8192, 2)
run_hy('p3-hy-50-41-9-8m-b2', [50, 41, 9], 8192, 2)
run_hy('p3-hy-49-42-9-8m-b2', [49, 42, 9], 8192, 2)

# Part 4: Build isolated libtile-comm.so with jfsFlag.bs.multiPath=1 & outorderComp=1 (only on Clos6/Clos2!)
tp_orig = (src_dir / 'src/comm/udma/tilexr_udma_transport.cpp').read_text()
old_flag = '        qpAttr.ub.jfsFlag.value = 2;\n        qpAttr.ub.tokenValue = TILEXR_UDMA_TOKEN_VALUE;\n        qpAttr.ub.rnrRetry = 7;\n        qpAttr.ub.extMode.piType = 0;\n        qpAttr.ub.extMode.cstmFlag.bs.sqCstm = 0;\n        qpAttr.ub.extMode.sqebbNum = TILEXR_UDMA_SQ_DEPTH;\n        qpAttr.ub.tokenIdHandle = state.tokenHandle;\n        ret = loader_.RaCtxQpCreate(\n            state.ctxHandle, &qpAttr, &state.qpInfo, &state.qpHandle);\n        if (ret != 0 || state.qpHandle == nullptr) {\n            TILEXR_LOG(ERROR) << "TileXR shared UDMA QP creation failed'
assert tp_orig.count(old_flag) == 1
mp_src = work / 'mp_src'
shutil.copytree(src_dir, mp_src)
new_flag = old_flag.replace('qpAttr.ub.jfsFlag.value = 2;', 'qpAttr.ub.jfsFlag.value = 2;\n        if (qpIdx < UDMAGroupedDirectQpBase(qpCount_)) { qpAttr.ub.jfsFlag.bs.multiPath = 1; qpAttr.ub.jfsFlag.bs.outorderComp = 1; }', 1)
(mp_src / 'src/comm/udma/tilexr_udma_transport.cpp').write_text(tp_orig.replace(old_flag, new_flag, 1))
mp_bld = work / 'mp_bld'
r_cfg = subprocess.run(['bash', '-c', f'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && cmake -S {mp_src} -B {mp_bld} -DTILEXR_BUILD_COLLECTIVES=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_EP=OFF'], capture_output=True, text=True, timeout=180)
r_bld = subprocess.run(['bash', '-c', f'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && cmake --build {mp_bld} --target tile-comm -j 16'], capture_output=True, text=True, timeout=180) if r_cfg.returncode == 0 else r_cfg
mp_so = mp_bld / 'src/comm/libtile-comm.so'
print(json.dumps(dict(stage='mp_build', ok=(r_bld.returncode == 0 and mp_so.is_file()))), flush=True)
if r_bld.returncode == 0 and mp_so.is_file():
    run_hy('p4-mp1-c6-8m-b2', [0, 1, 0], 8192, 2, 400, mp_bld / 'src/comm')
    run_hy('p4-mp1-hy-50-42-8', [50, 42, 8], 8192, 2, 400, mp_bld / 'src/comm')
'''

r = subprocess.run(SSH + ['python3 -'], input=REMOTE, capture_output=True, text=True, timeout=900)
(local / 'stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'stderr.log').write_text(r.stderr, encoding='utf-8')
for ln in r.stdout.splitlines():
    try:
        o = json.loads(ln)
        if isinstance(o, dict) and 'stage' in o:
            print(json.dumps(o), flush=True)
    except Exception:
        pass
assert r.returncode == 0, r.stderr[-700:]
