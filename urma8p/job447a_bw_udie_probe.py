# Copyright (c) 2026 TileXR Project.
# 复用已构建的 cq-exp-bw4-nocopy 与 cq-exp-bw3-fastpost（零重编译），
# 验证单 UDie 带宽上限假说（Fullmesh+Clos2 同 UDie vs Fullmesh+Clos6 跨 UDie）及 15 口重配权重上限。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
from job447a_health import health
import re

REMOTE_PROBE = r'''import concurrent.futures, hashlib, json, os, platform, re, socket, subprocess, time
from pathlib import Path

assert platform.node() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
vdir = base / 'cq-exp-bw4-nocopy'
binary = vdir / 'diag_port_burn'
lib = vdir / 'libtilexr-collectives.so'
obj = vdir / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
assert binary.is_file() and lib.is_file() and obj.is_file()
assert hashlib.sha256(obj.read_bytes()).hexdigest().startswith('0ab1cecab330bbd6')

fp_obj = base / 'cq-exp-bw3-fastpost/tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
fp_linked = hashlib.sha256(fp_obj.read_bytes()).hexdigest()
print(json.dumps(dict(stage='reuse_check', nocopy_ok=True, fp_linked=fp_linked)), flush=True)

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not idle'

rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rank in rootinfo['rank_list']:
    dev = int(rank['device_id'])
    for level in rank['level_list']:
        layer, kind = int(level['net_layer']), level['net_type']
        if not (layer == 0 and kind == 'TOPO_FILE_DESC' or layer == 1 and kind == 'CLOS'):
            continue
        for addr in level['rank_addr_list']:
            if addr.get('addr_type') != 'EID':
                continue
            names = addr['ports']
            role = 'fullmesh' if layer == 0 else 'clos' + str(len(names))
            for name in names:
                u, p = map(int, name.split('/'))
                ports.append(dict(device=dev, udie=u, port=p, role=role))
assert len(ports) == 120

def sample_ports_now(active_fn):
    def one(pt):
        b = active_fn()
        res = subprocess.run(
            ['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
             '-i', str(pt['device']), '-u', str(pt['udie']), '-p', str(pt['port']), '-time', '1000'],
            capture_output=True, text=True, timeout=15
        )
        a = active_fn()
        vals = dict(re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9]+(?:\.[0-9]+)?)\s+MB/sec', res.stdout))
        if res.returncode != 0 or set(vals) != {'TX', 'RX'}:
            return None
        return dict(**pt, active=(b and a), TX=float(vals['TX']), RX=float(vals['RX']))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        return [x for x in pool.map(one, ports) if x]

def summarize_groups(samples):
    active = [x for x in samples if x['active']]
    out = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in active if x['role'] == role]
        if not sub:
            continue
        by_dev = {}
        for x in sub:
            by_dev.setdefault(x['device'], []).append(x)
        dev_tx = [sum(p['TX'] for p in r) for r in by_dev.values()]
        out.append(dict(
            role=role, n=len(sub),
            gt100=sum(1 for x in sub if x['TX'] > 100.0 or x['RX'] > 100.0),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            card_tx=[round(min(dev_tx), 1), round(sum(dev_tx) / len(dev_tx), 1), round(max(dev_tx), 1)],
        ))
    return len(active), out

def run_diag(tag, weights, chunk_kib, batch, iters, sample_ports=False):
    assert_idle()
    rdir = vdir / ('probe-' + tag)
    rdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    libs = [vdir, base / 'build/src/comm', base / 'build/src/diagnostics',
            cann / 'lib64', cann / 'aarch64-linux/lib64',
            Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH'] = ':'.join(str(p) for p in libs) + ':' + env.get('LD_LIBRARY_PATH', '')
    env['LD_PRELOAD'] = str(lib)
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env.update(
        TILEXR_COMM_ID='127.0.0.1:' + str(port),
        TILEXR_KERNEL_VARIANT='urma_fullmesh_clos8',
        TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_ENABLE_SDMA='1',
        TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
        TILEXR_HYBRID8_CHUNK_KIB=str(chunk_kib), TILEXR_HYBRID8_BATCH=str(batch),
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
        procs.append(subprocess.Popen([str(binary), str(rk), '134217728', '10', str(iters)], env=env, stdout=f, stderr=subprocess.STDOUT))
    def window_state():
        b, e = [], []
        for rk in range(8):
            txt = (rdir / f'rank{rk}.log').read_text(errors='replace')
            b.append('"timed_begin"' in txt); e.append('"timed_end"' in txt)
        return all(b), any(e)
    samples = []
    if sample_ports:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 40:
            if any(p.poll() is not None for p in procs): break
            if window_state() == (True, False):
                time.sleep(0.5)
                samples = sample_ports_now(lambda: window_state() == (True, False))
                break
            time.sleep(0.2)
    t_wait = time.monotonic()
    rcs = []
    for p in procs:
        try: rcs.append(p.wait(timeout=max(5, 240 - (time.monotonic() - t_wait))))
        except subprocess.TimeoutExpired:
            for q in procs:
                if q.poll() is None: q.kill()
            rcs.append(-9)
    for f in handles: f.close()
    if samples:
        (rdir / 'port-samples.json').write_text(json.dumps(samples, indent=2), encoding='utf-8')
    recs, errs = [], []
    for rk in range(8):
        for ln in (rdir / f'rank{rk}.log').read_text(errors='replace').splitlines():
            if 'FAIL' in ln and len(errs) < 2: errs.append(ln[:140])
            try:
                o = json.loads(ln)
                if isinstance(o, dict) and o.get('mode') == 'DIAGNOSTIC_NO_COPYOUT': recs.append(o)
            except Exception: pass
    active_n, groups = summarize_groups(samples) if samples else (0, [])
    rates = [round(o['remote_payload_GBps'], 2) for o in recs]
    us_vals = [round(o['mean_us'], 1) for o in recs]
    print(json.dumps(dict(
        stage='udie_probe', case=tag, weights=weights, chunk=chunk_kib, batch=batch, iters=iters,
        ok=(all(rc == 0 for rc in rcs) and len(recs) == 8),
        us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
        rem_min=min(rates) if rates else None, rem_max=max(rates) if rates else None,
        active=active_n, groups=groups, err=errs,
    )), flush=True)
    assert_idle()

# 1. Pure single-role ceilings (no copyout)
run_diag('only-clos6', [0, 1, 0], 2048, 4, 400, False)
run_diag('only-clos2', [0, 0, 1], 2048, 4, 400, False)
# 2. Same-UDie contention test: Fullmesh (7p) + Clos2 (2p) = 9 ports on ONE UDie
run_diag('same-udie-f7c2', [7, 0, 2], 2048, 4, 400, False)
# 3. Cross-UDie 2-plane sum test: Fullmesh (7p, UDie A) + Clos6 (6p, UDie B)
run_diag('xudie-f7c6', [7, 6, 0], 2048, 4, 400, False)
run_diag('xudie-f35c29', [35, 29, 0], 2048, 4, 400, False)
# 4. 15-port re-weighted for UDie balance: UDie A (F+C2) vs UDie B (C6)
run_diag('hy15-7-8-2', [7, 8, 2], 2048, 4, 400, False)
run_diag('hy15-27-29-8', [27, 29, 8], 2048, 4, 400, False)
# 5. Sustained 120-port sample on best 15-port UDie-balanced weight [27, 29, 8]
run_diag('hy15-bal-ports', [27, 29, 8], 2048, 4, 16000, True)
'''

before = health()
r = subprocess.run(ssh + ['python3 -'], input=REMOTE_PROBE, capture_output=True, text=True, timeout=600)
(local / 'bw-udie-probe-stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'bw-udie-probe-stderr.log').write_text(r.stderr, encoding='utf-8')
fp_linked = None
for line in r.stdout.splitlines():
    try:
        o = json.loads(line)
        if isinstance(o, dict) and o.get('stage') == 'reuse_check':
            fp_linked = o['fp_linked']
        elif isinstance(o, dict) and o.get('stage') == 'udie_probe':
            print(json.dumps(o), flush=True)
    except Exception:
        pass
assert r.returncode == 0 and fp_linked, 'udie_probe failed: ' + r.stderr[-500:]

# 6. Formal full-copyout (bw3_fastpost, 8/8 validated) with UDie-balanced weights
for tag, w in [
    ('j447-cqx8-fp-f7c6', [7, 6, 0]),
    ('j447-cqx8-fp-27-29-8', [27, 29, 8]),
]:
    v, rc = call(tag, dict(
        action='run_smoke', operator_mode='hybrid', weights=w,
        variant_dir='cq-exp-bw3-fastpost', linked=fp_linked,
        watch_occupancy=False, peer_bytes=134217728, checks=8, warmup=10,
        iterations=400, batches=1, run_seconds=180, chunk_kib=2048, payload_batch=2,
        require_device_status=True, timeout=260,
    ))
    assert v and 'ranks' in v and len(v['ranks']) == 8
    rates = [round(y['remote_payload_GBps'], 2) for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
    us_vals = [round(y['mean_us'], 1) for x in v['ranks'] for y in x['records'] if 'mean_us' in y]
    print(json.dumps(dict(
        stage='formal_reweight', case=tag, weights=w, status=v['status'],
        val=sum(x['validated'] for x in v['ranks']),
        us=round(sum(us_vals) / len(us_vals), 1) if us_vals else None,
        rem_min=min(rates) if rates else None, rem_max=max(rates) if rates else None,
    )), flush=True)
    st, rc2 = call(tag + '-after', dict(action='inspect_device_availability', timeout=45))
    assert not rc2 and st['idle_device_count'] == 8 and not st['processes']

after = health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters', matched=len(both), missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
