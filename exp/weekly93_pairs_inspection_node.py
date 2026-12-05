"""只读核对本节点双机启动门禁失败、已登记进程和当前卡占用。"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import subprocess


def channel_failure_details(ranks):
    assert len(ranks) == 8 and all(r['stage'] == 'init_communication_groups' and not r['samples'] for r in ranks)
    logs, errors, port_context = [], [], []
    def clean(line):
        return '[redacted]' if re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I) else line[:500]
    for rank in sorted(ranks, key=lambda r:r['rank']):
        for level in ('debug', 'run'):
            roots = [('host', Path('/root/ascend/log') / level / 'plog'),
                     ('device', Path('/root/ascend/log') / level / ('device-' + str(rank['local_rank'])))]
            for kind, base in roots:
                prefix = 'plog-' if kind == 'host' else 'device-'
                for path in sorted(base.glob(prefix + str(rank['pid']) + '_*'))[-2:]:
                    if not path.is_file():
                        continue
                    with path.open('rb') as stream:
                        raw = stream.read(2097152)
                        if path.stat().st_size > len(raw):
                            stream.seek(max(len(raw), path.stat().st_size - 2097152))
                            raw += b'\n' + stream.read(2097152)
                    lines = raw.decode(errors='replace').splitlines()
                    port_context.extend(dict(rank=rank['rank'], message=clean(line)) for line in lines
                        if re.search(r'GetDeviceListenPort|HCCL_NPU_SOCKET_PORT_RANGE|[Ee]rrno.*98|[Aa]ddress already', line))
                    selected = [(i,line) for i,line in enumerate(lines) if '[ERROR]' in line]
                    logs.append(dict(rank=rank['rank'], kind=kind, file=path.name, errors_found=len(selected),
                                     read_truncated=path.stat().st_size > 4194304))
                    for index, line in selected[:4]:
                        errors.append(dict(rank=rank['rank'], kind=kind, file=path.name,
                            message=clean(line), context=[clean(row) for row in lines[max(0,index-1):index+2]]))
    errors.sort(key=lambda row:row['message'].split('2026-12-05-', 1)[-1])
    libraries = [r.get('loaded_runtime_libraries', []) for r in ranks]
    return dict(rank_results=[dict(rank=r['rank'], pid=r['pid'], status=r['status'],
        error=clean(r.get('error','')), cleanup=r['cleanup'], cleanup_completed=r.get('cleanup_completed')) for r in ranks],
        cleanup_completed=sum(r.get('cleanup_completed') is True for r in ranks), logs_scanned=len(logs),
        first_hccl_errors=errors[:6], same_library_maps_all_ranks=bool(libraries[0]) and all(l == libraries[0] for l in libraries),
        port_selection_context=port_context[:12],
        loaded_runtime_libraries=libraries[0],
        library_fingerprint=hashlib.sha256(json.dumps(libraries[0], sort_keys=True).encode()).hexdigest())


def main():
    root = Path('/home/c00996840/ai/exp')
    output = root / 'run' / RUN_ID
    base = root / '.exp-validation' / RUN_ID
    owner = json.loads((output / 'node-owner.json').read_text()) if (output / 'node-owner.json').is_file() else {}
    done = json.loads((output / 'node-result.json').read_text()) if (output / 'node-result.json').is_file() else {}
    assert done and done['run_id'] == RUN_ID and done['status'] == 'failed'
    if owner:
        assert owner['run_id'] == RUN_ID
    ranks = [json.loads(path.read_text()) for path in output.glob('rank-*.json')]
    assert all(row['run_id'] == RUN_ID for row in ranks)
    pids = {row['pid'] for row in ranks}
    pids.update(row[key] for row in (owner, done) for key in ('owner_pid', 'torchrun_pid') if key in row)
    live_owned, unknown = [], []
    for pid in pids:
        proc = Path('/proc') / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            if RUN_ID in command or (proc / 'cwd').resolve(strict=True) == base:
                live_owned.append(pid)
        except OSError:
            if proc.exists():
                unknown.append(pid)
    helpers = dict(__name__='occupancy_helpers', OWNED_PATHS=[str(base), str(output)])
    exec(compile(OCCUPANT_SOURCE, '<occupancy-helpers>', 'exec'), helpers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(helpers['inspect'], range(8)))
    complete = all(d['state'] in ('idle', 'busy') for d in devices) and not unknown
    active = {p['pid']:p for d in devices for p in d['processes']}
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete,
        run_id=RUN_ID, read_only=True, completion_recorded=True,
        node_reason=done.get('reason'), forced_kill=done.get('forced_kill'),
        torchrun_started=any('torchrun_pid' in row for row in (owner, done)),
        ranks_reported=len(ranks), rank_stages=sorted({r['stage'] for r in ranks}),
        live_owned_pids=live_owned, process_identity_unknown=unknown,
        current_safe_to_use=all(d['state'] == 'idle' for d in devices),
        nonidle_devices=[d['device'] for d in devices if d['state'] != 'idle'],
        occupant_names=sorted({p.get('process_name', 'unavailable') for p in active.values()}),
        owned_occupant_pids=[p['pid'] for p in active.values() if p.get('belongs_to_exp_benchmark') is True],
        tests_restarted=False, processes_terminated=False)
    if globals().get('READ_TORCHRUN_ERRORS', False):
        path = output / 'torchrun.log'
        errors = []
        if path.is_file():
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 1048576))
                raw = stream.read(1048576).decode(errors='replace')
            selected = [line[:400] for line in raw.splitlines() if re.search(
                r'Error|Exception|error:|not found|No such|failed|timed out|Timeout|EADDRINUSE|Address already', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
            selected = list(dict.fromkeys(selected))
            errors = selected[:6] + selected[-6:] if len(selected) > 12 else selected
        report.update(torchrun_exit_code=done.get('torchrun_exit_code'), node_error_type=done.get('error_type'),
            launch_safe_to_use=done.get('launch_safe_to_use'), torchrun_log_found=path.is_file(),
            error_excerpt=errors, release_marker_found=(output / 'launch-release.json').is_file())
    if globals().get('CHANNEL_FAILURE', False):
        report.update(channel_failure_details(ranks))
    if globals().get('PORT_DETAILS_ONLY', False):
        library = Path('/home/c00996840/pkg/cann-9.3.0/lib64/libhcomm.so')
        data = library.read_bytes()
        matches = []
        for term in (b"Can't find rankId", b'HCCL_NPU_SOCKET_PORT_RANGE and cache it', b'use default port[%u] and cache it'):
            start = 0
            for _ in range(3):
                found = data.find(term, start)
                if found < 0:
                    break
                left = data.rfind(b'\0', max(0,found-500), found)
                right = data.find(b'\0', found, min(len(data), found+500))
                matches.append(data[max(0,left+1):right if right >= 0 else found+300].decode(errors='replace')[:700])
                start = found + len(term)
        report['runtime_port_selection_literals'] = list(dict.fromkeys(matches))[:8]
        report['runtime_hcomm_sha256'] = hashlib.sha256(data).hexdigest()
        report['runtime_port_range_fallback_literal_found'] = b'HCCL_NPU_SOCKET_PORT_RANGE and cache it' in data
        try:
            p = subprocess.run(['ss', '-H', '-lntp', 'sport = :16666'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            report['host_tcp_16666'] = dict(exit_code=p.returncode, lines=[line[:400]
                for line in p.stdout.decode(errors='replace').splitlines()[:8]])
        except Exception as exc:
            report['host_tcp_16666'] = dict(error_type=type(exc).__name__)
        report['device_listener_owner_established'] = False
        for key in ('rank_results', 'error_excerpt', 'loaded_runtime_libraries'):
            report.pop(key, None)
        report['first_hccl_errors'] = report['first_hccl_errors'][:2]
    filename = 'pair-port-inspection.json' if globals().get('PORT_DETAILS_ONLY', False) else (
        'pair-channel-failure-inspection.json' if globals().get('CHANNEL_FAILURE', False) else 'pair-launch-inspection.json')
    (output / filename).write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
