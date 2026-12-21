# Copyright (c) 2026 TileXR Project.
# 在服务器 2（作业 5ad4b6f3，复用 f85f3104 洁净构建）隔离目录 clos7_ablation 中，
# 单变量对照 7+7+7（21 Jetty：每 peer 1 Clos6 + 1 Clos2 + 1 Fullmesh）vs 7+14+7（28 Jetty）
# vs 现网 7+14+14（35 Jetty）的端到端带宽与 64/120 物理端口均衡性。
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
local = Path('D:/work/TileXR-results') / JOB_ID / 'clos-7jetty-1'
local.mkdir(parents=True, exist_ok=True)

REMOTE = r'''import concurrent.futures, json, os, platform, re, shutil, socket, subprocess, tempfile, time
from pathlib import Path

assert platform.node() == 'hyperinstance-x5zzr-00003'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'b96dcddc-76fa-4b23-9c4b-add520c7cebc'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
root = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-zc-f85f3104-h2')
src_base = root / 'source'
bld = root / 'build'
binary = bld / 'tests/collectives/test_urma_fullmesh_clos8'
lib_orig = bld / 'src/collectives/libtilexr-collectives.so'
assert binary.is_file() and lib_orig.is_file()

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not idle'

assert_idle()

rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rk in rootinfo['rank_list']:
    dev = int(rk['device_id'])
    for lv in rk['level_list']:
        ly, kt = int(lv['net_layer']), lv['net_type']
        if not (ly == 0 and kt == 'TOPO_FILE_DESC' or ly == 1 and kt == 'CLOS'): continue
        for a in lv['rank_addr_list']:
            if a.get('addr_type') != 'EID': continue
            nms = a['ports']; role = 'fullmesh' if ly == 0 else 'clos' + str(len(nms))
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
            if res: rows[res[0]] = res[1]
    inactive = [k for k, v in rows.items() if v[:2] != ['link', 'LINK_ACTIVE']]
    print(json.dumps(dict(stage='health', count=len(rows), inactive=inactive)), flush=True)
    assert len(rows) == 120 and not inactive
    return rows

before = check_health()

work = root / 'clos7_ablation'
if work.exists(): shutil.rmtree(work)
work.mkdir()

linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

cfg_orig = (src_base / 'src/collectives/kernels/alltoall_hybrid8_config.h').read_text()
old_split = """    const uint64_t m = a + (b - a) / 2U;
    const uint64_t n = b + (elements - b) / 2U;"""
old_qp = """    return lane == 0U ? 32U + slot : lane < 3U ? 2U * slot + lane - 1U : 16U + 2U * slot + lane - 3U;"""
assert old_split in cfg_orig and old_qp in cfg_orig

# V1: 7+7+7 contiguous QPs: Fullmesh 32..38, Clos6 0..6 (lane 1 only), Clos2 16..22 (lane 3 only)
cfg_7_7_7_seq = cfg_orig.replace(
    old_split,
    '    const uint64_t m = b;\n    const uint64_t n = elements;',
    1
).replace(
    old_qp,
    '    return lane == 0U ? 32U + slot : lane == 1U ? slot : lane == 3U ? 16U + slot : 2U * slot;',
    1
)

# V2: 7+7+7 even QPs: Fullmesh 32..38, Clos6 0,2..12 (lane 1 only), Clos2 16,18..28 (lane 3 only)
cfg_7_7_7_even = cfg_orig.replace(
    old_split,
    '    const uint64_t m = b;\n    const uint64_t n = elements;',
    1
)

# V3: 7+14+7: Fullmesh 32..38, Clos6 0..13 (2 lanes/peer), Clos2 16..22 (1 lane/peer)
cfg_7_14_7 = cfg_orig.replace(
    old_split,
    '    const uint64_t m = a + (b - a) / 2U;\n    const uint64_t n = elements;',
    1
).replace(
    old_qp,
    '    return lane == 0U ? 32U + slot : lane < 3U ? 2U * slot + lane - 1U : 16U + slot;',
    1
)

variants = [
    ('v_7_7_7_seq', cfg_7_7_7_seq),
    ('v_7_7_7_even', cfg_7_7_7_even),
    ('v_7_14_7', cfg_7_14_7),
]

vdirs = {}
with tempfile.TemporaryDirectory() as d:
    td = Path(d)
    k_copy = td / 'kernels'
    shutil.copytree(src_base / 'src/collectives/kernels', k_copy)
    opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src_base/'3rdparty', src_base/'include', k_copy]]
    for name, cfg_txt in variants:
        (k_copy / 'alltoall_hybrid8_config.h').write_text(cfg_txt)
        raw_o = td / (name + '.o')
        cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(k_copy / 'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'), '-o', str(raw_o)]
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, name + ': ' + r.stderr[-500:]
        vd = work / name
        (vd / 'tilexr/kernels').mkdir(parents=True)
        shutil.copyfile(lib_orig, vd / lib_orig.name)
        out_o = vd / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
        subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', str(raw_o), '--static', '--allow-multiple-definition', '-o', str(out_o)], cwd=d, check=True, timeout=30)
        vdirs[name] = vd

print(json.dumps(dict(stage='clos7_build', count=len(vdirs))), flush=True)

def sample_ports(target_roles):
    sel = [pt for pt in ports if pt['role'] in target_roles]
    def one(pt):
        d, u, p = pt['device'], pt['udie'], pt['port']
        r = subprocess.run(['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
                            '-i', str(d), '-u', str(u), '-p', str(p)], capture_output=True, text=True, timeout=10)
        m_tx = re.search(r'TX:\s*([0-9.]+)\s*MB/sec', r.stdout)
        m_rx = re.search(r'RX:\s*([0-9.]+)\s*MB/sec', r.stdout)
        if r.returncode == 0 and m_tx and m_rx:
            return dict(d=d, u=u, p=p, role=pt['role'], tx=float(m_tx.group(1)), rx=float(m_rx.group(1)))
        return None
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        res = [x for x in pool.map(one, sel) if x]
    return res

def summarize(samples):
    gr = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        rs = [s for s in samples if s['role'] == role]
        if not rs: continue
        txs = [s['tx'] for s in rs]; rxs = [s['rx'] for s in rs]
        w_tx = min(rs, key=lambda x: x['tx'])
        w_rx = min(rs, key=lambda x: x['rx'])
        gr.append(dict(
            role=role, n=len(rs),
            tx=[round(min(txs), 1), round(sum(txs)/len(txs), 1), round(max(txs), 1)],
            rx=[round(min(rxs), 1), round(sum(rxs)/len(rxs), 1), round(max(rxs), 1)],
            min_tx_p=f"{w_tx['d']}:{w_tx['u']}/{w_tx['p']}",
            min_rx_p=f"{w_rx['d']}:{w_rx['u']}/{w_rx['p']}",
        ))
    return len(samples), gr

def run_case(tag, vname, weights, ck, bt, iters, sample_roles=None, timeout_s=300):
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
        TILEXR_HYBRID8_FULLMESH_WEIGHT=str(weights[0]),
        TILEXR_HYBRID8_CLOS6_WEIGHT=str(weights[1]),
        TILEXR_HYBRID8_CLOS2_WEIGHT=str(weights[2]),
        TILEXR_HYBRID8_CHUNK_KIB=str(ck),
        TILEXR_HYBRID8_BATCH=str(bt),
        ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',
        ASCEND_GLOBAL_LOG_LEVEL='3',
        ASCEND_PROCESS_LOG_PATH=str(rdir / 'plog'),
    )
    procs, hs = [], []
    for rk in range(8):
        f = (rdir / f'rank{rk}.log').open('w'); hs.append(f)
        procs.append(subprocess.Popen([str(binary), str(rk), '134217728', '8', '10', str(iters), '1'], env=env, stdout=f, stderr=subprocess.STDOUT))
    samples = []
    if sample_roles:
        t0 = time.time()
        while time.time() - t0 < 90:
            if all('timed_begin' in (rdir / f'rank{rk}.log').read_text(errors='replace') for rk in range(8)):
                break
            if any(p.poll() is not None for p in procs):
                break
            time.sleep(0.2)
        time.sleep(1.5)
        if all(p.poll() is None for p in procs):
            samples = sample_ports(sample_roles)
            if any('timed_end' in (rdir / f'rank{rk}.log').read_text(errors='replace') for rk in range(8)):
                samples = []
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=timeout_s))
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
    an, gr = summarize(samples) if samples else (0, [])
    rems = sorted(round(o['remote_payload_GBps'], 2) for o in recs)
    algs = sorted(round(o['alg_GBps'], 2) for o in recs)
    us_v = [o['mean_us'] for o in recs]
    print(json.dumps(dict(
        stage='clos7', case=tag, v=vname, w=weights, ck=ck, bt=bt, iters=iters,
        val=val, us=round(sum(us_v)/len(us_v), 1) if us_v else None,
        rem=rems[len(rems)//2] if rems else None,
        alg=algs[len(algs)//2] if algs else None,
        act=an, gr=gr, err=errs,
    )), flush=True)
    assert_idle()

# 1. Pure Clos [0, 64, 20]: 7+7+7 (seq & even) and 7+14+7 + 64-port sampling!
run_case('c7seq-clos-2m-b8', 'v_7_7_7_seq', [0, 64, 20], 2048, 8, 400)
run_case('c7seq-clos-4m-b4', 'v_7_7_7_seq', [0, 64, 20], 4096, 4, 400)
run_case('c7seq-clos-8k-64p', 'v_7_7_7_seq', [0, 64, 20], 2048, 8, 8000, ('clos6', 'clos2'), 360)
run_case('c7even-clos-2m-b8', 'v_7_7_7_even', [0, 64, 20], 2048, 8, 400)
run_case('c714-clos-2m-b8', 'v_7_14_7', [0, 64, 20], 2048, 8, 400)

# 2. 15-port Hybrid [47, 42, 12]: 7+7+7 (seq & even) and 7+14+7 + 120-port sampling!
run_case('c7seq-hy-2m-b8', 'v_7_7_7_seq', [47, 42, 12], 2048, 8, 400)
run_case('c7seq-hy-4m-b4', 'v_7_7_7_seq', [47, 42, 12], 4096, 4, 400)
run_case('c7seq-hy-12k-120p', 'v_7_7_7_seq', [47, 42, 12], 2048, 8, 12000, ('fullmesh', 'clos6', 'clos2'), 420)
run_case('c7even-hy-2m-b8', 'v_7_7_7_even', [47, 42, 12], 2048, 8, 400)
run_case('c714-hy-12k-120p', 'v_7_14_7', [47, 42, 12], 2048, 8, 12000, ('fullmesh', 'clos6', 'clos2'), 420)

after = check_health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters', matched=len(both), missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
'''

r = subprocess.run(SSH + ['python3 -'], input=REMOTE, capture_output=True, text=True, timeout=1500)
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
