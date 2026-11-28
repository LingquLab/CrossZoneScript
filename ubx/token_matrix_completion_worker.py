import concurrent.futures
import hashlib
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import time


DEVICES = list(range(16))

def occupancy():
    def probe(i):
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(i)], capture_output=True, text=True, timeout=12)
            return p.returncode == 0 and not re.search(r'Process id\s*:', p.stdout) and ('No process in device.' in p.stdout or re.search(r'NPU ID\s*:\s*' + str(i) + r'(\s|$)', p.stdout) is not None)
        except Exception:
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(probe, DEVICES))


def main(c):
    if c['action'] == 'check':
        cards = occupancy()
        return {'ready': all(cards), 'unavailable': [DEVICES[i] for i, free in enumerate(cards) if not free]}
    root = Path(c['root'])
    assert root in [Path('/root/ubx-token-merge-matrix-d23ffa56'), Path('/root/ubx-token-matrix-completion-b62d45ee')]
    if c['action'] == 'export':
        import tarfile
        case = root / c['run_id']
        assert case.parent == root and case.is_dir()
        archive = root / (c['run_id'] + '.results.tar.gz')
        files = [p for p in case.rglob('*') if p.is_file() and not p.is_symlink() and (p.suffix in ['.json', '.bin'] or p.name in ['stdout.log', 'stderr.log']) and 'logs' not in p.relative_to(case).parts]
        assert sum(p.stat().st_size for p in files) < 4 * 1024**3
        with tarfile.open(archive, 'w:gz', compresslevel=1) as tar:
            for p in files:
                tar.add(p, arcname=str(p.relative_to(case)), recursive=False)
        return {'status': 'PASS', 'archive': str(archive), 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'bytes': archive.stat().st_size, 'files': len(files)}
    if c['action'] == 'gate':
        case = root / c['run_id']
        if c.get('signal') and case.is_dir():
            (case / c['signal']).touch()
        return {'ready': (case / 'ready').is_file()}
    package = root / c.get('profile', 'off')
    assert (package / 'bin/ubx_full_intra').is_file()
    assert c['bs'] in (32,64,128) and c['mt'] in (1,2,4)
    receipt=json.loads((root/'build-receipt.json').read_text())
    assert receipt['revision']=='5dad797c1711f4208f5ac2ec873b1943f7d39be9'
    for name,digest in receipt['artifacts'].items():
        if name.startswith(c['profile']+'/'):assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
    route=root/'inputs'/('routes-bs%d.bin'%c['bs'])
    assert hashlib.sha256(route.read_bytes()).hexdigest()==receipt['routes'][str(c['bs'])]['sha256']
    for nic in ['hrn5_' + str(i) for i in range(8)]:
        port = Path('/sys/class/infiniband') / nic / 'ports/1'
        gid = (port / 'gids' / str(c['gid_index'])).read_text().strip().replace(':', '').lower()
        assert gid.startswith('00000000000000000000ffff'), 'Selected GID is not IPv4-mapped'
        assert (port / 'gid_attrs/types' / str(c['gid_index'])).read_text().strip() == 'RoCE v2'
    if not all(occupancy()):
        return {'status': 'BUSY', 'launched': False}
    case = root / c['run_id']
    case.mkdir(exist_ok=False)
    if c.get('gated'):
        (case / 'ready').touch()
        gate_deadline = time.monotonic() + 90
        while not (case / 'go').is_file():
            if (case / 'abort').is_file() or time.monotonic() > gate_deadline:
                return {'status': 'ABORTED', 'launched': False}
            time.sleep(0.2)
    if not all(occupancy()):
        return {'status': 'BUSY', 'launched': False}
    raw = subprocess.check_output(['bash', '-c', 'source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1\nenv -0'])
    env = dict(x.decode().split('=', 1) for x in raw.split(b'\0') if b'=' in x)
    values = {'RANK_SIZE': 32, 'TILEXR_COMM_ID': c['coordinator'] + ':' + str(c['port']), 'TILEXR_ENABLE_IPC': 1, 'TILEXR_IPC_SCOPE': 'local', 'TILEXR_ENABLE_RDMA': 1, 'TILEXR_ENABLE_UDMA': 0, 'TILEXR_ENABLE_SDMA': 0, 'TILEXR_RDMA_MODE': 'aiv', 'TILEXR_RDMA_DMA_MODE': 'indep_ub', 'TILEXR_RDMA_DB_MODE': 'hard', 'TILEXR_RDMA_GID_INDEX': c['gid_index'], 'TILEXR_RDMA_MTU': 4096, 'TILEXR_RDMA_TIMEOUT_MS': 30000, 'TILEXR_UBX_BS': c['bs'], 'TILEXR_UBX_EXPERTS': 384, 'TILEXR_UBX_ROUNDS': c['rounds'], 'TILEXR_UBX_CARDS_PER_SERVER': 16, 'TILEXR_UBX_SEND_CORES': 16, 'TILEXR_UBX_RECV_CORES': 16, 'TILEXR_UBX_RELAY_CORES': 16, 'TILEXR_UBX_CORES': 56, 'TILEXR_UBX_CAPTURE': int(c.get('profile') == 'on'), 'TILEXR_UBX_EVENT_TIMING': 1, 'TILEXR_UBX_STAGE_LOG': int(c.get('stage_log', False)), 'TILEXR_UBX_SYNC_STAGES': int(c.get('diagnostic', False)), 'TILEXR_UBX_PACKET_CAPTURE': 0, 'TILEXR_UBX_REUSE': 0, 'TILEXR_UBX_INTRA_ONLY': 0, 'TILEXR_UBX_CLOCK_START': 1, 'TILEXR_UBX_ROUTES_FILE': route, 'TILEXR_UBX_WARMUP_ROUNDS': c['warmup'], 'TILEXR_UBX_EXPECT_COPIES': 0, 'TILEXR_UBX_MAX_TOKENS': c['mt']}
    env.update({k: str(v) for k, v in values.items()})
    if c.get('diagnostic'):
        env.update(ASCEND_GLOBAL_LOG_LEVEL='1', ASCEND_SLOG_PRINT_TO_STDOUT='1')
    for name in ['ASCEND_RT_VISIBLE_DEVICES', 'ASCEND_VISIBLE_DEVICES', 'RANK_TABLE_FILE', 'HCCL_RANK_TABLE_FILE']:
        env.pop(name, None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['ASCEND_PROCESS_LOG_PATH'] = str(case / 'logs')
    (case / 'config.json').write_text(json.dumps(c, indent=2))
    env['LD_LIBRARY_PATH'] = str(package / 'lib') + ':' + env.get('LD_LIBRARY_PATH', '')
    jobs = []
    handles = []
    timeout = False
    network = Path('/proc/sys/net/ipv4/conf/all/accept_local')
    original_network = network.read_text().strip()
    (case / 'network-before.json').write_text(json.dumps({'accept_local': original_network}))
    try:
        # Network configuration is observed only; this runner never changes sysctls.
        for local_rank, device in enumerate(DEVICES):
            rank = c['node'] * 16 + local_rank
            d = case / ('rank-%d' % rank)
            d.mkdir()
            (d / 'records').mkdir()
            child = env.copy()
            child.update(RANK=str(rank), DEVICE_ID=str(device), TILEXR_RDMA_DEVICE='hrn5_' + str(device // 2), TILEXR_RDMA_PORT='1')
            out, err = open(d / 'stdout.log', 'wb'), open(d / 'stderr.log', 'wb')
            handles.extend([out, err])
            p = subprocess.Popen([str(package / 'bin/ubx_full_intra'), 'fp8e4m3', str(d / 'records'), c['capture']], env=child, stdout=out, stderr=err, start_new_session=True)
            jobs.append((rank, p, d))
        deadline = time.monotonic() + c['timeout']
        while any(p.poll() is None for _, p, _ in jobs):
            if (case / 'abort').is_file():
                break
            if any(p.poll() not in (None, 0) for _, p, _ in jobs):
                break
            if time.monotonic() > deadline:
                timeout = True
                break
            time.sleep(1)
    finally:
        try:
            for _, p, _ in jobs:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGTERM)
            for _, p, _ in jobs:
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=5)
            for f in handles:
                f.close()
        finally:
            (case / 'network-state-after.json').write_text(json.dumps({'before': original_network, 'after': network.read_text().strip(), 'modified_by_this_task': False}))
    rows = []
    for rank, p, d in jobs:
        summaries = [json.loads(f.read_text()) for f in (d / 'records').glob('*.summary.json')]
        valid = len(summaries) == c['rounds'] and sorted(s.get('round', -1) for s in summaries) == list(range(c['rounds']))
        for s in summaries:
            required = {'mode': 'full', 'max_tokens': c['mt'], 'experts': 384, 'batch': c['bs'], 'rank_size': 32, 'total_cores': 56, 'send_cores': 16, 'recv_cores': 16, 'relay_cores': 16, 'intra_core_count': 8, 'device_barrier_status': 0, 'dtype': 'fp8e4m3'}
            valid = valid and all(s.get(k) == v for k, v in required.items()) and bool(s.get('correctness')) and bool(s.get('clock_start')) and bool(s.get('call_includes_sleep'))
            valid = valid and all(s.get(k, 0) > 0 for k in ['output_rows', 'rdma_data_bytes', 'data_wqes', 'mem_records']) and bool(s.get('warmup')) == (s.get('round', -1) < c['warmup'])
        captures=list((d/'records').glob('*.records.bin'))
        clocks=list((d/'records').glob('*.clock.json'))
        valid=valid and len(clocks)==c['rounds'] and len(captures)==(c['rounds'] if c['profile']=='on' else 0)
        valid=valid and all(s.get('capture_lanes')==(112 if c['profile']=='on' else 0) and s.get('dropped')==0 and s.get('event_timing') is True and s.get('dispatch_event_us',0)>0 for s in summaries)
        row = {'rank': rank, 'pid': p.pid, 'exit': p.returncode, 'rounds': len(summaries), 'correct': bool(valid)}
        if not valid:
            row['summary_fields'] = sorted(set(k for s in summaries for k in s))[:80]
        row['dispatch_event_us'] = [s.get('dispatch_event_us') for s in summaries if not s.get('warmup')]
        if not valid:
            row['stderr_tail'] = (d / 'stderr.log').read_text(errors='replace').splitlines()[-3:]
            row['stdout_tail'] = (d / 'stdout.log').read_text(errors='replace').splitlines()[-3:]
        if not valid:
            import re
            errors = []
            for name in ['stdout.log', 'stderr.log']:
                with (d / name).open(errors='replace') as log:
                    for line in log:
                        if re.search(r'\bERROR\b|\bERROR_CODE\b|aiv.*exception|vector.*exception|device.*error', line, re.I):
                            errors.append(line.strip()[:1400])
                            if len(errors) >= 4:
                                break
                if len(errors) >= 4:
                    break
            row['runtime_errors'] = errors
        rows.append(row)
    result = {'status': 'PASS' if len(rows) == 16 and all(r['correct'] and r['exit'] == 0 for r in rows) and not timeout else 'FAIL', 'timed_out': timeout, 'ranks': rows, 'bs':c['bs'],'max_tokens':c['mt'],'run_id':c['run_id'],'route_sha256':hashlib.sha256(route.read_bytes()).hexdigest(),'warmup':c['warmup'],'rounds':c['rounds'],'profiling': c.get('profile') == 'on', 'msprof': False, 'network_accept_local': Path('/proc/sys/net/ipv4/conf/all/accept_local').read_text().strip()}
    (case / 'result.json').write_text(json.dumps(result))
    return result


try:
    result = main(json.loads(sys.argv[1]))
except Exception as e:
    result = {'status': 'ERROR', 'error_type': type(e).__name__}
print(json.dumps(result))
