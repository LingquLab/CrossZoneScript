# Copyright (c) 2026 TileXR Project.
# 同机同 1 GiB/rank 规格对照 HCCL 默认、CCU_SCHED、CCU_SCHED+双通道：
# 先采空载背景，再核对源码口径、plog 实际生效算法，并在稳定传输窗口采全部 120 物理端点 TX/RX。
from job447a_port_measure import local, ssh, subprocess, json
from job447a_health import health

REMOTE_SCRIPT = r'''import concurrent.futures, json, os, platform, re, shutil, signal, subprocess, time
from pathlib import Path

assert platform.node() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
cann = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert cann.name == 'cann-9.2.2', str(cann)

def assert_idle():
    q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
    assert q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 8, 'NPUs not all idle'

assert_idle()

# 1. Inspect hccl_test alltoall formula from CANN source
src_root = cann / 'tools/hccl_test'
src_hits = []
for p in sorted(src_root.rglob('*alltoall*')):
    if p.is_file() and p.suffix in ('.cc', '.cpp', '.h') and 'alltoallv' not in p.name.lower():
        for i, line in enumerate(p.read_text(errors='replace').splitlines(), 1):
            if any(k in line for k in ('HcclAlltoAll(', 'alg_bandwidth', 'bandwidth', 'sendCount', 'data_size', 'data->count')):
                src_hits.append(f'{p.name}:L{i}: {line.strip()[:120]}')
print(json.dumps(dict(stage='hccl_alltoall_formula', excerpts=src_hits[:6])), flush=True)

# 2. Build alltoall_test in isolated directory (never touch existing builds/qualifications)
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
work = base / 'hccl-routing-447a'
hccl_dir = work / 'hccl_test'
binary = hccl_dir / 'bin/alltoall_test'
if not binary.is_file():
    work.mkdir(parents=True, exist_ok=True)
    if not hccl_dir.exists():
        shutil.copytree(src_root, hccl_dir)
    build_cmd = (
        'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && '
        'export PATH=/usr/local/openmpi/bin:$PATH && '
        'make -C ' + str(hccl_dir) + ' MPI_HOME=/usr/local/openmpi ASCEND_DIR=' + str(cann) + ' op=alltoall_test'
    )
    br = subprocess.run(['bash', '-c', build_cmd], capture_output=True, text=True, timeout=180)
    if br.returncode != 0 or not binary.is_file():
        build_cmd2 = (
            'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && '
            'export PATH=/usr/local/openmpi/bin:$PATH && '
            'make -C ' + str(hccl_dir) + ' MPI_HOME=/usr/local/openmpi ASCEND_DIR=' + str(cann) + ' -j8'
        )
        br = subprocess.run(['bash', '-c', build_cmd2], capture_output=True, text=True, timeout=240)
    assert br.returncode == 0 and binary.is_file(), 'Build failed: ' + br.stderr[-400:]

# 3. Parse and strictly validate all 120 physical endpoints from /etc/hccl_rootinfo.json
rootinfo = json.loads(Path('/etc/hccl_rootinfo.json').read_text())
ports = []
for rank in rootinfo['rank_list']:
    dev = int(rank['device_id'])
    seen = set()
    counts = {'fullmesh': 0, 'clos6': 0, 'clos2': 0}
    for level in rank['level_list']:
        layer, kind = int(level['net_layer']), level['net_type']
        if not (layer == 0 and kind == 'TOPO_FILE_DESC' or layer == 1 and kind == 'CLOS'):
            continue
        for addr in level['rank_addr_list']:
            if addr.get('addr_type') != 'EID':
                continue
            names = addr['ports']
            if layer == 0:
                assert len(names) == 1
                role = 'fullmesh'
            else:
                assert len(names) in (2, 6)
                role = 'clos' + str(len(names))
            for name in names:
                u, p = map(int, name.split('/'))
                assert (u, p) not in seen
                seen.add((u, p))
                counts[role] += 1
                ports.append(dict(device=dev, udie=u, port=p, role=role))
    assert counts == {'fullmesh': 7, 'clos6': 6, 'clos2': 2}, (dev, counts)
assert len(ports) == 120

def sample_ports_now(active_fn=None):
    def one(pt):
        b = True if active_fn is None else active_fn()
        res = subprocess.run(
            ['/usr/local/Ascend/driver/tools/hccn_tool', '-g', '-bandwidth',
             '-i', str(pt['device']), '-u', str(pt['udie']), '-p', str(pt['port']), '-time', '1000'],
            capture_output=True, text=True, timeout=15
        )
        a = True if active_fn is None else active_fn()
        vals = dict(re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9]+(?:\.[0-9]+)?)\s+MB/sec', res.stdout))
        if res.returncode != 0 or set(vals) != {'TX', 'RX'}:
            return None
        return dict(**pt, active=(b and a), TX=float(vals['TX']), RX=float(vals['RX']))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        return [x for x in pool.map(one, ports) if x]

def summarize_groups(samples):
    active = [x for x in samples if x['active']]
    groups = []
    for role in ('fullmesh', 'clos6', 'clos2'):
        sub = [x for x in active if x['role'] == role]
        if not sub:
            continue
        by_dev = {}
        for x in sub:
            by_dev.setdefault(x['device'], []).append(x)
        dev_tx = [sum(p['TX'] for p in rows) for rows in by_dev.values()]
        dev_rx = [sum(p['RX'] for p in rows) for rows in by_dev.values()]
        worst = min(sub, key=lambda x: min(x['TX'], x['RX']))
        groups.append(dict(
            role=role,
            n=len(sub),
            gt100=sum(1 for x in sub if x['TX'] > 100.0 or x['RX'] > 100.0),
            tx=[round(min(x['TX'] for x in sub), 1), round(sum(x['TX'] for x in sub) / len(sub), 1), round(max(x['TX'] for x in sub), 1)],
            rx=[round(min(x['RX'] for x in sub), 1), round(sum(x['RX'] for x in sub) / len(sub), 1), round(max(x['RX'] for x in sub), 1)],
            card_tx=[round(min(dev_tx), 1), round(sum(dev_tx) / len(dev_tx), 1), round(max(dev_tx), 1)],
            card_rx=[round(min(dev_rx), 1), round(sum(dev_rx) / len(dev_rx), 1), round(max(dev_rx), 1)],
            worst=dict(d=worst['device'], u=worst['udie'], p=worst['port'], tx=round(worst['TX'], 1), rx=round(worst['RX'], 1)),
        ))
    return len(active), groups

# 4. Idle background baseline across all 120 endpoints
idle_samples = sample_ports_now(None)
(work / 'idle-port-samples.json').write_text(json.dumps(idle_samples, indent=2), encoding='utf-8')
idle_n, idle_groups = summarize_groups(idle_samples)
print(json.dumps(dict(stage='idle_bg', n=idle_n, groups=[dict(role=g['role'], n=g['n'], tx_max=g['tx'][2], rx_max=g['rx'][2], tx_mean=g['tx'][1], rx_mean=g['rx'][1]) for g in idle_groups])), flush=True)

def parse_alltoall_rows(stdout):
    rows = []
    for line in stdout.splitlines():
        m = re.match(r'^\s*(\d+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*(\w+)', line)
        if m:
            rows.append(dict(
                bytes=int(m.group(1)),
                us=float(m.group(2)),
                alg_GBps=float(m.group(3)),
                rem_GBps=round(float(m.group(3)) * 7.0 / 8.0, 3),
                chk=m.group(4),
            ))
    return rows

def base_env(plog_dir, log_level='3', extra=None):
    env = dict(os.environ)
    env['PATH'] = '/usr/local/openmpi/bin:/usr/local/Ascend/driver/tools:' + env.get('PATH', '')
    env['LD_LIBRARY_PATH'] = ':'.join([
        str(cann / 'lib64'),
        str(cann / 'aarch64-linux/lib64'),
        '/usr/local/Ascend/driver/lib64/driver',
        '/usr/local/Ascend/driver/lib64/common',
        '/usr/local/openmpi/lib',
        env.get('LD_LIBRARY_PATH', ''),
    ])
    env['ASCEND_RT_VISIBLE_DEVICES'] = '0,1,2,3,4,5,6,7'
    env['ASCEND_GLOBAL_LOG_LEVEL'] = log_level
    env['ASCEND_PROCESS_LOG_PATH'] = str(plog_dir)
    for k in ('HCCL_OP_EXPANSION_MODE', 'HCCL_UB_MULTI_CHANNEL_NUM', 'HCCL_ALGO'):
        env.pop(k, None)
    if extra:
        env.update(extra)
    return env

def mpi_cmd(iters, check_flag):
    return [
        '/usr/local/openmpi/bin/mpirun', '--allow-run-as-root', '--oversubscribe', '--bind-to', 'none',
        '-np', '8', str(binary), '-p', '8', '-b', '1G', '-e', '1G', '-f', '2', '-d', 'int32',
        '-w', '10', '-n', str(iters), '-c', str(check_flag),
    ]

cases = [
    ('hccl-default', {}),
    ('hccl-ccusched', {'HCCL_OP_EXPANSION_MODE': 'CCU_SCHED'}),
    ('hccl-ccusched-2ch', {'HCCL_OP_EXPANSION_MODE': 'CCU_SCHED', 'HCCL_UB_MULTI_CHANNEL_NUM': '2'}),
]

for cname, extra_env in cases:
    assert_idle()
    cdir = work / cname
    cdir.mkdir(parents=True, exist_ok=False)

    # A. Short info-level run to verify effective mode/algo in plog
    pdir = cdir / 'plog-probe'
    pdir.mkdir()
    r_probe = subprocess.run(mpi_cmd(5, 1), env=base_env(pdir, '1', extra_env), capture_output=True, text=True, timeout=180)
    (cdir / 'probe.log').write_text(r_probe.stdout + '\n---STDERR---\n' + r_probe.stderr, encoding='utf-8')
    plog_hits = []
    for pf in sorted(pdir.rglob('*.log')):
        if pf.stat().st_size > 20_000_000:
            continue
        for line in pf.read_text(errors='replace').splitlines():
            if any(k in line for k in ('HCCL_OP_EXPANSION_MODE', 'ApplyOpExpansionMode', 'HCCL_UB_MULTI_CHANNEL_NUM', 'CCU_SCHED', 'SelectAlgo', 'algoName')):
                txt = line.strip()[-150:]
                if txt not in plog_hits and len(plog_hits) < 4:
                    plog_hits.append(txt)
    assert_idle()

    # B. Clean unsampled 1 GiB benchmark (-w 10 -n 50 -c 1)
    bdir = cdir / 'plog-bench'
    bdir.mkdir()
    r_bench = subprocess.run(mpi_cmd(50, 1), env=base_env(bdir, '3', extra_env), capture_output=True, text=True, timeout=180)
    (cdir / 'bench.log').write_text(r_bench.stdout + '\n---STDERR---\n' + r_bench.stderr, encoding='utf-8')
    bench_rows = parse_alltoall_rows(r_bench.stdout)
    assert r_bench.returncode == 0 and len(bench_rows) == 1 and bench_rows[0]['chk'] == 'success', f'{cname} bench failed: rc={r_bench.returncode} rows={bench_rows}'
    assert_idle()

    # C. Sustained 120-endpoint physical-port sampling (-w 10 -n 12000 -c 0 -> ~32-40s transfer window)
    sdir = cdir / 'plog-sample'
    sdir.mkdir()
    with (cdir / 'sample-mpi.log').open('w') as slog:
        proc = subprocess.Popen(mpi_cmd(12000, 0), env=base_env(sdir, '3', extra_env),
                                stdout=slog, stderr=subprocess.STDOUT, start_new_session=True)
        started = False
        t0 = time.monotonic()
        while time.monotonic() - t0 < 25:
            if proc.poll() is not None:
                break
            q = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=10)
            if q.returncode == 0 and q.stdout.count('No running processes found in NPU') == 0:
                started = True
                break
            time.sleep(0.5)
        time.sleep(2.5)
        samples = sample_ports_now(lambda: proc.poll() is None) if (started and proc.poll() is None) else []
        try:
            rc_s = proc.wait(timeout=240)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            rc_s = proc.wait(timeout=20)
    (cdir / 'port-samples.json').write_text(json.dumps(samples, indent=2), encoding='utf-8')
    sample_rows = parse_alltoall_rows((cdir / 'sample-mpi.log').read_text(errors='replace'))
    active_n, groups = summarize_groups(samples)
    print(json.dumps(dict(
        stage='hccl_case',
        case=cname,
        env=extra_env,
        bench=bench_rows[0],
        s_rc=rc_s,
        s_bench=sample_rows[0] if sample_rows else None,
        active=active_n,
        groups=groups,
        plog=plog_hits,
    ), ensure_ascii=False), flush=True)
    assert_idle()
'''

before = health()
r = subprocess.run(ssh + ['python3 -'], input=REMOTE_SCRIPT, capture_output=True, text=True, timeout=1100)
(local / 'hccl-routing-stdout.log').write_text(r.stdout, encoding='utf-8')
(local / 'hccl-routing-stderr.log').write_text(r.stderr, encoding='utf-8')
for line in r.stdout.splitlines():
    try:
        v = json.loads(line)
    except Exception:
        continue
    if isinstance(v, dict) and 'stage' in v:
        print(json.dumps(v, ensure_ascii=False), flush=True)
if r.returncode != 0:
    raise RuntimeError('hccl_routing failed: ' + r.stderr[-500:])
after = health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters',
    matched=len(both),
    missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
