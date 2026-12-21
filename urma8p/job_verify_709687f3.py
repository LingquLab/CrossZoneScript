# Copyright (c) 2026 TileXR Project.
# 双机并行洁净 CMake 编译与全量验证已推送的 Zero-Copy 正式提交 566d8936：
# host1 (447a, port 30784): 400-4000 轮快速全功能与带宽验证（抢在作业到期前完成）；
# host2 (5ad4, port 30151): 4000-16000 轮长测 + 56/120 物理端点共同窗口实采。
import argparse, hashlib, json, subprocess
from pathlib import Path

PROD_REV = '709687f303af0e4cc7e2d3e8c67eab161ae514ea'
KEY = Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert KEY.is_file()

HOSTS = {
    'host1': dict(
        job_id='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5',
        port=30784,
        hostname='hyperinstance-q5fbm-00004',
        boot_id='bc07163e-8f78-4e9f-98cc-e064de5c2183',
        root='/home/ma-user/modelarts/user-job-dir/clock/urma8p-zc-566d8936-h1',
        long_ports=False,
    ),
    'host2': dict(
        job_id='5ad4b6f3-7694-4c40-84f1-55959309c9fe',
        port=30151,
        hostname='hyperinstance-x5zzr-00003',
        boot_id='b96dcddc-76fa-4b23-9c4b-add520c7cebc',
        root='/home/ma-user/modelarts/user-job-dir/clock/urma8p-qp21-709687f3-h2',
        long_ports=True,
    ),
}

ap = argparse.ArgumentParser()
ap.add_argument('--args-file', required=True)
args = json.loads(Path(ap.parse_args().args_file).read_text(encoding='utf-8'))
cfg = HOSTS[args['host']]

SSH = [
    'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
    '-i', str(KEY), '-p', str(cfg['port']),
    'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',
]
local = Path('D:/work/TileXR-results') / cfg['job_id'] / 'qp21-709687f3'
local.mkdir(parents=True, exist_ok=True)

repo = local / 'repo'
if not (repo / '.git').is_dir():
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
subprocess.run(['git', '-C', str(repo), 'fetch', '-q', '--depth=1',
                'https://github.com/LingquLab/TileXR.git', PROD_REV],
               check=True, timeout=180, capture_output=True)
tar_path = local / 'candidate.tar.gz'
subprocess.run(['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(tar_path), PROD_REV], check=True)
tar_bytes = tar_path.read_bytes()
tar_sha = hashlib.sha256(tar_bytes).hexdigest()

ur = subprocess.run(SSH + [f"mkdir -p {cfg['root']} && cat > {cfg['root']}/candidate.tar.gz"],
                    input=tar_bytes, capture_output=True, timeout=180)
assert ur.returncode == 0, 'upload failed: ' + ur.stderr.decode(errors='replace')[-400:]

REMOTE = r'''import concurrent.futures, hashlib, json, os, platform, re, shutil, socket, subprocess, tarfile, time
from pathlib import Path

assert platform.node() == '__HOSTNAME__', platform.node()
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == '__BOOT_ID__'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
root = Path('__ROOT__')
archive = root / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == '__TAR_SHA__'
LONG_PORTS = __LONG_PORTS__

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
    assert len(rows) == 120 and not inactive, (len(rows), inactive[:5])
    return rows

before = check_health()

# Clean CMake build of 566d8936
src_dir = root / 'source'
bld_dir = root / 'build'
if src_dir.exists(): shutil.rmtree(src_dir)
if bld_dir.exists(): shutil.rmtree(bld_dir)
src_dir.mkdir()
with tarfile.open(archive) as tar:
    for m in tar.getmembers():
        assert not Path(m.name).is_absolute() and '..' not in Path(m.name).parts
    tar.extractall(src_dir)

build_sh = r"""set -eo pipefail
cd "$TASK_ROOT/source"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/ascend-toolkit/latest
export PATH="$ASCEND_HOME_PATH/tools/bisheng_compiler/bin:$ASCEND_HOME_PATH/compiler/ccec_compiler/bin:$PATH"
source scripts/common_env.sh
cmake -S . -B "$TASK_ROOT/build" -DCMAKE_BUILD_TYPE=Release \
  -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
  -DTILEXR_BUILD_TESTS=ON -DBUILD_TESTING=ON \
  -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950DT -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT \
  -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF
cmake --build "$TASK_ROOT/build" --target test_urma_fullmesh8 test_urma_fullmesh_clos8 test_urma_alltoall8_control --parallel 8
"""
cb = subprocess.run(['bash', '-c', 'export TASK_ROOT=' + str(root) + '\n' + build_sh],
                    capture_output=True, text=True, timeout=600)
(root / 'cmake-build.log').write_text(cb.stdout + '\n---STDERR---\n' + cb.stderr, encoding='utf-8')
assert cb.returncode == 0, 'cmake build failed: ' + (cb.stderr[-600:] or cb.stdout[-600:])

arts = {}
for rel in (
    'build/src/collectives/libtilexr-collectives.so',
    'build/src/collectives/tilexr/kernels/tilexr_alltoall_urma_fullmesh8_kernel.o',
    'build/src/collectives/tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o',
):
    p = root / rel
    assert p.is_file(), rel
    arts[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
print(json.dumps(dict(stage='zc_cmake_build', rev='709687f3', host='__HOST_TAG__', artifacts=arts)), flush=True)

def sample_ports_now(target_ports, active_fn):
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
        return [x for x in pool.map(one, target_ports) if x]

def summarize(samples):
    act = [x for x in samples if x['active']]; out = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in act if x['role'] == role]
        if not sub: continue
        out.append(dict(
            role=role, n=len(sub),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            rx=[round(min(x['RX'] for x in sub), 1), round(sum(x['RX'] for x in sub) / len(sub), 1), round(max(x['RX'] for x in sub), 1)],
        ))
    return len(act), out

def run_case(tag, bin_name, zc, peer_bytes, checks, warmup, iters, fm_ck, fm_bt, hy_ck, hy_bt, weights, sample_roles=None, timeout_s=360, qp_count=21, six_port=7):
    assert_idle()
    binary = bld_dir / 'tests/collectives' / bin_name
    rdir = root / ('run-' + tag)
    if rdir.exists(): shutil.rmtree(rdir)
    rdir.mkdir()
    env = dict(os.environ)
    libs = [bld_dir / 'src/collectives', bld_dir / 'src/comm', bld_dir / 'src/diagnostics',
            cann / 'lib64', cann / 'aarch64-linux/lib64',
            Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH'] = ':'.join(str(p) for p in libs) + ':' + env.get('LD_LIBRARY_PATH', '')
    with socket.socket() as s: s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT=str(qp_count), TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=str(six_port),
        TILEXR_8P_ZERO_COPY=('1' if zc else '0'),
        TILEXR_FULLMESH8_CHUNK_KIB=str(fm_ck), TILEXR_FULLMESH8_BATCH=str(fm_bt),
        TILEXR_HYBRID8_CHUNK_KIB=str(hy_ck), TILEXR_HYBRID8_BATCH=str(hy_bt),
        TILEXR_HYBRID8_FULLMESH_WEIGHT=str(weights[0]),
        TILEXR_HYBRID8_CLOS6_WEIGHT=str(weights[1]),
        TILEXR_HYBRID8_CLOS2_WEIGHT=str(weights[2]),
        TILEXR_HYBRID8_WAIT_ITERATIONS='100000000',
        ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',
        ASCEND_GLOBAL_LOG_LEVEL='3',
        ASCEND_PROCESS_LOG_PATH=str(rdir / 'plog'),
    )
    procs, hs = [], []
    for rk in range(8):
        f = (rdir / f'rank{rk}.log').open('w'); hs.append(f)
        procs.append(subprocess.Popen([str(binary), str(rk), str(peer_bytes), str(checks), str(warmup), str(iters), '1'],
                                      env=env, stdout=f, stderr=subprocess.STDOUT))
    def ws():
        b, e = [], []
        for rk in range(8):
            t = (rdir / f'rank{rk}.log').read_text(errors='replace')
            b.append('"timed_begin"' in t); e.append('"timed_end"' in t)
        return all(b), any(e)
    samples = []
    if sample_roles:
        tports = [p for p in ports if p['role'] in sample_roles]
        t0 = time.monotonic()
        while time.monotonic() - t0 < 120:
            if any(p.poll() is not None for p in procs): break
            if ws() == (True, False):
                time.sleep(0.5)
                samples = sample_ports_now(tports, lambda: ws() == (True, False))
                break
            time.sleep(0.25)
    t_w = time.monotonic()
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=max(5, timeout_s - (time.monotonic() - t_w))))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None: q.kill()
            rcs.append(-9)
    for f in hs: f.close()
    recs, errs = [], []
    val_ranks = 0
    for rk in range(8):
        txt = (rdir / f'rank{rk}.log').read_text(errors='replace')
        hc = hp = hr = False
        for ln in txt.splitlines():
            if 'FAIL' in ln and len(errs) < 2: errs.append(ln[:140])
            try: o = json.loads(ln)
            except Exception: continue
            if not isinstance(o, dict): continue
            if o.get('correctness') == 'PASS': hc = True
            if o.get('check') == 'PASS' and o.get('device_status') == 'PASS':
                hp = True; recs.append(o)
            if o.get('release') == 'PASS': hr = True
        if rcs[rk] == 0 and hc and hp and hr: val_ranks += 1
    an, gr = summarize(samples) if samples else (0, [])
    rems = sorted(round(o['remote_payload_GBps'], 2) for o in recs)
    algs = sorted(round(o['alg_GBps'], 2) for o in recs)
    us_v = [o['mean_us'] for o in recs]
    mean_us = round(sum(us_v) / len(us_v), 1) if us_v else None
    print(json.dumps(dict(
        stage='qp21_formal', host='__HOST_TAG__', case=tag, bin=bin_name, qp=qp_count, zc=zc, w=weights,
        ck=(fm_ck if bin_name == 'test_urma_fullmesh8' else hy_ck),
        bt=(fm_bt if bin_name == 'test_urma_fullmesh8' else hy_bt),
        iters=iters, status=('PASS' if val_ranks == 8 and not errs else 'FAIL'),
        val=val_ranks, us=mean_us,
        rem=[rems[0], rems[len(rems)//2], rems[-1]] if rems else None,
        alg=[algs[0], algs[len(algs)//2], algs[-1]] if algs else None,
        act=an, gr=gr, err=errs,
    )), flush=True)
    assert_idle()
    assert val_ranks == 8 and not errs, f'{tag} failed: val={val_ranks} err={errs}'
    return mean_us

# 1. Real 21-QP (7 Clos6 + 7 Clos2 + 7 Fullmesh, 21 RaCtxQpImport/rank!) alternating control + WS compat
run_case('qp21-alt-ws-512', 'test_urma_alltoall8_control', False, 512, 8, 2, 20, 64, 16, 2048, 2, [7, 6, 2])
run_case('qp21-alt-zc-512', 'test_urma_alltoall8_control', True, 512, 8, 2, 20, 64, 16, 2048, 8, [51, 42, 8])

# 2. Real 21-QP Pure Fullmesh8 Zero-Copy (4k & 10k + 56 ports)
run_case('qp21-fm8-zc-4k', 'test_urma_fullmesh8', True, 134217728, 8, 10, 4000, 8192, 2, 2048, 8, [7, 6, 2])
run_case('qp21-fm8-zc-10k-56p', 'test_urma_fullmesh8', True, 134217728, 8, 10, 10000, 8192, 2, 2048, 8, [7, 6, 2], ('fullmesh',), 360)

# 3. Real 21-QP Pure Clos [0, 64, 20] Zero-Copy (4k & 8k + 64 ports)
run_case('qp21-clos-zc-4k', 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 4000, 8192, 2, 2048, 8, [0, 64, 20])
run_case('qp21-clos-zc-8k-64p', 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 8000, 8192, 2, 2048, 8, [0, 64, 20], ('clos6', 'clos2'), 360)

# 4. Real 21-QP 15-port Hybrid (29 AIVs) weight sweep -> auto-pick fastest for 4k & 16k + 120 ports!
cand_weights = [
    ('w51-42-8', [51, 42, 8]),
    ('w52-42-7', [52, 42, 7]),
    ('w50-42-8', [50, 42, 8]),
    ('w51-42-7', [51, 42, 7]),
]
best_w, best_us = [51, 42, 8], 1e9
for wtag, w in cand_weights:
    u = run_case('qp21-hy-' + wtag, 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 400, 8192, 2, 2048, 8, w)
    if u is not None and u < best_us:
        best_us = u; best_w = w
run_case('qp21-hy-best-4k', 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 4000, 8192, 2, 2048, 8, best_w)
run_case('qp21-hy-best-16k-120p', 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 16000, 8192, 2, 2048, 8, best_w, ('fullmesh', 'clos6', 'clos2'), 480)

# 5. Backward-compat 39-QP verification
run_case('qp39-alt-zc-512', 'test_urma_alltoall8_control', True, 512, 8, 2, 20, 64, 16, 2048, 8, best_w, None, 180, 39, 16)
run_case('qp39-hy-zc-400', 'test_urma_fullmesh_clos8', True, 134217728, 8, 10, 400, 8192, 2, 2048, 8, best_w, None, 240, 39, 16)

after = check_health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters', host='__HOST_TAG__', matched=len(both), missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
'''

payload = (REMOTE
           .replace('__HOSTNAME__', cfg['hostname'])
           .replace('__BOOT_ID__', cfg['boot_id'])
           .replace('__ROOT__', cfg['root'])
           .replace('__TAR_SHA__', tar_sha)
           .replace('__HOST_TAG__', args['host'])
           .replace('__LONG_PORTS__', 'True' if cfg['long_ports'] else 'False'))
r = subprocess.run(SSH + ['python3 -'], input=payload, capture_output=True, text=True, timeout=1600)
(local / 'stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'stderr.log').write_text(r.stderr, encoding='utf-8')
for ln in r.stdout.splitlines():
    try:
        o = json.loads(ln)
        if isinstance(o, dict) and 'stage' in o:
            print(json.dumps(o), flush=True)
    except Exception:
        pass
if r.returncode != 0:
    raise RuntimeError(args['host'] + ' verify failed: ' + r.stderr[-600:])
