# Copyright (c) 2026 TileXR Project.
# 第二台独立 8P Ascend950DT 主机（作业 5ad4b6f3，端口 30151）交叉验证：
# 1) 120 端口健康与空载检查；2) 独立一次性 HCCL alltoall_test 资格（4 KiB-1 GiB）；
# 3) 从零完整 CMake 编译已推送的 71b3922b 源码；4) 交替控制面、4000-20000 轮长测与 56/120 端点共同窗口实采。
import hashlib, json, subprocess, tempfile
from pathlib import Path

JOB_ID = '5ad4b6f3-7694-4c40-84f1-55959309c9fe'
SSH_PORT = 30151
PROD_REV = '71b3922b69af6d7f40631354503e4a812cbddeba'
KEY = Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert KEY.is_file()
SSH = [
    'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
    '-i', str(KEY), '-p', str(SSH_PORT),
    'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',
]

local = Path('D:/work/TileXR-results') / JOB_ID / 'crosshost-71b3922b'
local.mkdir(parents=True, exist_ok=True)

# 1. Fetch exact committed revision 71b3922b on green and package clean tar.gz
repo = local / 'repo-71b3922b'
if not (repo / '.git').is_dir():
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
subprocess.run(['git', '-C', str(repo), 'fetch', '-q', '--depth=1',
                'https://github.com/LingquLab/TileXR.git', PROD_REV],
               check=True, timeout=180, capture_output=True)
tar_path = local / 'candidate-71b3922b.tar.gz'
subprocess.run(['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(tar_path), PROD_REV], check=True)
tar_bytes = tar_path.read_bytes()
tar_sha = hashlib.sha256(tar_bytes).hexdigest()
print(json.dumps(dict(stage='archive_ready', rev=PROD_REV[:8], bytes=len(tar_bytes), sha256=tar_sha[:16])), flush=True)

# 2. Stream source archive to dedicated isolated directory on new host (never touch any existing path)
up_cmd = (
    'mkdir -p /home/ma-user/modelarts/user-job-dir/clock/urma8p-5ad4b6f3 && '
    'cat > /home/ma-user/modelarts/user-job-dir/clock/urma8p-5ad4b6f3/candidate.tar.gz'
)
ur = subprocess.run(SSH + [up_cmd], input=tar_bytes, capture_output=True, timeout=180)
assert ur.returncode == 0, 'upload failed: ' + ur.stderr.decode(errors='replace')[-400:]

REMOTE_VERIFY = r'''import concurrent.futures, hashlib, json, os, platform, re, shutil, socket, subprocess, tarfile, time
from pathlib import Path

assert platform.node() == 'hyperinstance-x5zzr-00003', platform.node()
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'b96dcddc-76fa-4b23-9c4b-add520c7cebc'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2', str(cann)
root = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5ad4b6f3')
archive = root / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == '__TAR_SHA__'

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not idle'

assert_idle()

# Parse all 120 physical endpoints from /etc/hccl_rootinfo.json
rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rk in rootinfo['rank_list']:
    dev = int(rk['device_id'])
    seen = set()
    cnt = {'fullmesh': 0, 'clos6': 0, 'clos2': 0}
    for lv in rk['level_list']:
        ly, kt = int(lv['net_layer']), lv['net_type']
        if not (ly == 0 and kt == 'TOPO_FILE_DESC' or ly == 1 and kt == 'CLOS'):
            continue
        for a in lv['rank_addr_list']:
            if a.get('addr_type') != 'EID':
                continue
            nms = a['ports']
            role = 'fullmesh' if ly == 0 else 'clos' + str(len(nms))
            for nm in nms:
                u, p = map(int, nm.split('/'))
                assert (u, p) not in seen
                seen.add((u, p))
                cnt[role] += 1
                ports.append(dict(device=dev, udie=u, port=p, role=role))
    assert cnt == {'fullmesh': 7, 'clos6': 6, 'clos2': 2}, (dev, cnt)
assert len(ports) == 120

def check_health():
    def one(pt):
        d, u, p = pt['device'], pt['udie'], pt['port']
        try:
            r = subprocess.run(['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-port_info',
                                '-i', str(d), '-u', str(u), '-p', str(p)],
                               capture_output=True, text=True, timeout=10)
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
    assert len(rows) == 120 and not inactive, f'unhealthy ports: {len(rows)} inactive={inactive[:5]}'
    return rows

before = check_health()

# 3. Independent one-time HCCL alltoall_test qualification on this new host (4 KiB - 1 GiB)
hccl_dir = root / 'hccl_test'
hccl_bin = hccl_dir / 'bin/alltoall_test'
if not hccl_bin.is_file():
    if hccl_dir.exists():
        shutil.rmtree(hccl_dir)
    shutil.copytree(cann / 'tools/hccl_test', hccl_dir)
    bcmd = (
        'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && '
        'export PATH=/usr/local/openmpi/bin:$PATH && '
        'make -C ' + str(hccl_dir) + ' MPI_HOME=/usr/local/openmpi ASCEND_DIR=' + str(cann) + ' op=alltoall_test'
    )
    br = subprocess.run(['bash', '-c', bcmd], capture_output=True, text=True, timeout=240)
    assert br.returncode == 0 and hccl_bin.is_file(), 'hccl build failed: ' + br.stderr[-400:]

hccl_env = dict(os.environ)
hccl_env['PATH'] = '/usr/local/openmpi/bin:/usr/local/Ascend/driver/tools:' + hccl_env.get('PATH', '')
hccl_env['LD_LIBRARY_PATH'] = ':'.join([
    str(cann / 'lib64'), str(cann / 'aarch64-linux/lib64'),
    '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common',
    '/usr/local/openmpi/lib', hccl_env.get('LD_LIBRARY_PATH', ''),
])
hccl_env['ASCEND_RT_VISIBLE_DEVICES'] = '0,1,2,3,4,5,6,7'
hccl_env['ASCEND_GLOBAL_LOG_LEVEL'] = '3'
hccl_env['ASCEND_PROCESS_LOG_PATH'] = str(root / 'hccl-qual-plog')
hr = subprocess.run([
    '/usr/local/openmpi/bin/mpirun', '--allow-run-as-root', '--oversubscribe', '--bind-to', 'none',
    '-np', '8', str(hccl_bin), '-p', '8', '-b', '4K', '-e', '1G', '-f', '4', '-d', 'int32',
    '-w', '10', '-n', '50', '-c', '1',
], env=hccl_env, capture_output=True, text=True, timeout=300)
(root / 'hccl-qual.log').write_text(hr.stdout + '\n---STDERR---\n' + hr.stderr, encoding='utf-8')
qrows = []
for ln in hr.stdout.splitlines():
    m = re.match(r'^\s*(\d+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*(\w+)', ln)
    if m:
        qrows.append(dict(bytes=int(m.group(1)), us=float(m.group(2)), alg_GBps=float(m.group(3)),
                          rem_GBps=round(float(m.group(3)) * 7.0 / 8.0, 2), chk=m.group(4)))
assert hr.returncode == 0 and len(qrows) == 10 and all(x['chk'] == 'success' for x in qrows), f'hccl qual failed: rc={hr.returncode} rows={qrows}'
print(json.dumps(dict(stage='hccl_qual', count=len(qrows), all_pass=True, row_64m=qrows[7], row_1g=qrows[-1])), flush=True)
assert_idle()

# 4. Clean full CMake build of 71b3922b from scratch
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
    'build/tests/collectives/test_urma_fullmesh8',
    'build/tests/collectives/test_urma_fullmesh_clos8',
    'build/tests/collectives/test_urma_alltoall8_control',
):
    p = root / rel
    assert p.is_file(), rel
    arts[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
print(json.dumps(dict(stage='clean_cmake_build', rev='__REV8__', artifacts=arts)), flush=True)

def sample_ports_now(target_ports, active_fn):
    def one(pt):
        b = active_fn()
        res = subprocess.run(
            ['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
             '-i', str(pt['device']), '-u', str(pt['udie']), '-p', str(pt['port']), '-time', '1000'],
            capture_output=True, text=True, timeout=15
        )
        a = active_fn()
        vals = dict(re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9]+(?:\.[0-9]+)?)\s+MB/sec', res.stdout))
        if res.returncode != 0 or set(vals) != {'TX', 'RX'}: return None
        return dict(**pt, active=(b and a), TX=float(vals['TX']), RX=float(vals['RX']))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        return [x for x in pool.map(one, target_ports) if x]

def summarize_groups(samples):
    active = [x for x in samples if x['active']]
    out = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in active if x['role'] == role]
        if not sub: continue
        out.append(dict(
            role=role, n=len(sub),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            rx=[round(min(x['RX'] for x in sub), 1), round(sum(x['RX'] for x in sub) / len(sub), 1), round(max(x['RX'] for x in sub), 1)],
        ))
    return len(active), out

def run_case(tag, bin_name, peer_bytes, checks, warmup, iters, fm_chunk, fm_batch, hy_chunk, hy_batch, weights, sample_roles=None, timeout_s=420):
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
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
        TILEXR_FULLMESH8_CHUNK_KIB=str(fm_chunk), TILEXR_FULLMESH8_BATCH=str(fm_batch),
        TILEXR_HYBRID8_CHUNK_KIB=str(hy_chunk), TILEXR_HYBRID8_BATCH=str(hy_batch),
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
        procs.append(subprocess.Popen([str(binary), str(rk), str(peer_bytes), str(checks), str(warmup), str(iters), '1'],
                                      env=env, stdout=f, stderr=subprocess.STDOUT))
    def window_state():
        b, e = [], []
        for rk in range(8):
            txt = (rdir / f'rank{rk}.log').read_text(errors='replace')
            b.append('"timed_begin"' in txt); e.append('"timed_end"' in txt)
        return all(b), any(e)
    samples = []
    if sample_roles:
        target_ports = [p for p in ports if p['role'] in sample_roles]
        t0 = time.monotonic()
        while time.monotonic() - t0 < 120:
            if any(p.poll() is not None for p in procs): break
            if window_state() == (True, False):
                time.sleep(0.5)
                samples = sample_ports_now(target_ports, lambda: window_state() == (True, False))
                break
            time.sleep(0.25)
    t_wait = time.monotonic()
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=max(5, timeout_s - (time.monotonic() - t_wait))))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None: q.kill()
            rcs.append(-9)
    for f in handles: f.close()
    if samples:
        (rdir / 'port-samples.json').write_text(json.dumps(samples, indent=2), encoding='utf-8')
    perf_recs, errs = [], []
    val_ranks = 0
    for rk in range(8):
        txt = (rdir / f'rank{rk}.log').read_text(errors='replace')
        has_corr = has_perf = has_rel = False
        for ln in txt.splitlines():
            if 'FAIL' in ln and len(errs) < 2: errs.append(ln[:140])
            try: o = json.loads(ln)
            except Exception: continue
            if not isinstance(o, dict): continue
            if o.get('correctness') == 'PASS': has_corr = True
            if o.get('check') == 'PASS' and o.get('device_status') == 'PASS' and o.get('full_copyout') is True:
                has_perf = True; perf_recs.append(o)
            if o.get('release') == 'PASS': has_rel = True
        if rcs[rk] == 0 and has_corr and has_perf and has_rel: val_ranks += 1
    active_n, groups = summarize_groups(samples) if samples else (0, [])
    rates = [round(o['remote_payload_GBps'], 2) for o in perf_recs]
    us_vals = [round(o['mean_us'], 1) for o in perf_recs]
    print(json.dumps(dict(
        stage='xhost_reg', case=tag, bin=bin_name, weights=weights,
        chunk=(fm_chunk if bin_name == 'test_urma_fullmesh8' else hy_chunk),
        batch=(fm_batch if bin_name == 'test_urma_fullmesh8' else hy_batch),
        iters=iters, status=('PASS' if val_ranks == 8 and not errs else 'FAIL'),
        val=val_ranks, us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
        rem_min=min(rates) if rates else None, rem_max=max(rates) if rates else None,
        active=active_n, groups=groups, err=errs,
    )), flush=True)
    assert_idle()
    assert val_ranks == 8 and not errs, f'{tag} failed: val={val_ranks} err={errs}'

# 5. Cross-host regression suite on clean-built 71b3922b
run_case('alt-ctrl-512', 'test_urma_alltoall8_control', 512, 8, 2, 20, 64, 16, 2048, 2, [7, 6, 2], None, 180)
run_case('fm8-4k-1m-b2', 'test_urma_fullmesh8', 134217728, 8, 10, 4000, 1024, 2, 2048, 2, [7, 6, 2], None, 300)
run_case('fm8-10k-56ports', 'test_urma_fullmesh8', 134217728, 8, 10, 10000, 1024, 2, 2048, 2, [7, 6, 2], ('fullmesh',), 360)
run_case('clos062-4k-2m-b2', 'test_urma_fullmesh_clos8', 134217728, 8, 10, 4000, 1024, 2, 2048, 2, [0, 6, 2], None, 300)
run_case('hy762-4k-2m-b2', 'test_urma_fullmesh_clos8', 134217728, 8, 10, 4000, 1024, 2, 2048, 2, [7, 6, 2], None, 300)
run_case('hy762-20k-120ports', 'test_urma_fullmesh_clos8', 134217728, 8, 10, 20000, 1024, 2, 2048, 2, [7, 6, 2], ('fullmesh', 'clos6', 'clos2'), 480)

after = check_health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters', matched=len(both), missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
'''

payload = REMOTE_VERIFY.replace('__TAR_SHA__', tar_sha).replace('__REV8__', PROD_REV[:8])
r = subprocess.run(SSH + ['python3 -'], input=payload, capture_output=True, text=True, timeout=1800)
(local / 'crosshost-stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'crosshost-stderr.log').write_text(r.stderr, encoding='utf-8')
for ln in r.stdout.splitlines():
    try:
        o = json.loads(ln)
        if isinstance(o, dict) and 'stage' in o:
            print(json.dumps(o), flush=True)
    except Exception:
        pass
if r.returncode != 0:
    raise RuntimeError('crosshost verify failed: ' + r.stderr[-600:])
