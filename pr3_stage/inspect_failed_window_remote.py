"""指定失败窗的有界只读取证；不启动NPU、不清理资源。由上层注入固定身份。"""
import datetime
import json
import os
from pathlib import Path
import re
import types


def utc(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()


def safe(line, limit=360):
    line = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', str(line))
    if re.search(r'(?i)authorization|bearer\s|api[_-]?key|password|secret|access[_-]?token|https?://[^\s/]+@', line):
        return '[redacted sensitive diagnostic line]'
    return ''.join(c for c in line if c.isprintable() or c == ' ')[:limit]


def read_json(path):
    if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        return None
    return json.loads(path.read_text())


def main():
    resources = types.ModuleType('resources')
    exec(compile(RESOURCE_CODE, 'resource-probe', 'exec'), resources.__dict__)
    state = resources.snapshot()
    root = Path('/run/deepep-tilexr-pr3/out') / RUN_ID
    config = read_json(root / 'config.json') or {}
    assert not config or (config['run_id'] == RUN_ID and config['host'] == HOST)
    r = dict(host=HOST, run_id=RUN_ID, read_only=True, npu_workloads_started=False,
             root_exists=root.is_dir(), observed_utc=utc(__import__('time').time()),
             resource=state, files={}, cases=[])
    if HOST.endswith('.65') and RUN_ID=='ep32-e192-perf-full-mte-A1-a2ab6a8ad5':
        control=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs')/RUN_ID
        r['shared_prelaunch_markers']=dict(ready_count=len(list(control.glob('node*-ready.json'))),
            result_count=len(list(control.glob('node*-result.json'))),release_exists=(control/'release.json').exists())
    for name in ('config.json', 'result.json', 'failed.json', 'worker.log', 'plan.json'):
        p = root / name
        if p.is_file():
            r['files'][name] = dict(bytes=p.stat().st_size, mtime_utc=utc(p.stat().st_mtime))
    for name in ('result.json', 'failed.json'):
        data = read_json(root / name)
        if data is not None:
            r[name] = {k: safe(data[k], 600) if k == 'error' else data[k] for k in
                       ('status', 'exit_code', 'elapsed_seconds', 'cleanup_confirmed',
                        'ranks_verified', 'cases_verified', 'occupancy_before', 'occupancy_after',
                        'npu_workloads_started', 'error') if k in data}
    r['configuration'] = {k: config[k] for k in ('backend', 'transport', 'mode', 'trial',
        'bootstrap_port', 'window_seconds', 'deadline_epoch', 'candidate', 'worker_sha256') if k in config}
    prelaunch = read_json(root / 'prelaunch-resource.json')
    if prelaunch:
        r['prelaunch'] = dict(occupancy=prelaunch.get('occupancy'), snapshot=prelaunch.get('snapshot'))
    samples = root / 'samples'
    r['final_cleanup_records'] = len(list(samples.glob('rank*_cleanup.json')))
    for folder in sorted(samples.glob('*-t*')):
        if not folder.is_dir():
            continue
        files = sorted(folder.glob('rank*_benchmark.json'))
        rows = [read_json(p) for p in files]
        r['cases'].append(dict(case=folder.name, records=len(rows),
            local_ranks_match=sorted(x.get('rank', -1) for x in rows) == list(range(NODE * 8, (NODE + 1) * 8)),
            correctness_samples_passed=bool(rows) and all(x.get('correctness') == 'PASS' and
                len(x.get('measurement', {}).get('samples', [])) == 30 for x in rows),
            cleanup_flags_true=sum(x.get('cleanup_completed') is True for x in rows),
            model_identity_192_verified=bool(rows) and all(x.get('num_experts')==192 and x.get('experts_per_rank')==6 for x in rows),
            newest_record_utc=utc(max(p.stat().st_mtime for p in files)) if files else None,
            directory_mtime_utc=utc(folder.stat().st_mtime)))
    log = root / 'worker.log'
    if log.is_file():
        size = log.stat().st_size
        with log.open('rb') as stream:
            data = stream.read(4 * 1024 * 1024)
            if size > len(data):
                stream.seek(max(len(data), size - 512 * 1024))
                data += b'\n' + stream.read(512 * 1024)
        errors, frames, events = [], [], []
        pattern = re.compile(r'(?i)\berror\b|fatal|Traceback|AssertionError|RuntimeError|ValueError|Terminated|Killed|SIGTERM|timeout|507015|HostAllGather.*failed')
        for raw in data.decode('utf-8', errors='replace').splitlines():
            line = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', raw).strip()
            if line.startswith('{'):
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                event = obj.get('event')
                if isinstance(event, str):
                    events.append({k: obj[k] for k in ('event', 'case', 'timer', 'rank', 'ranks', 'iterations') if k in obj})
                if obj.get('status') in ('FAIL', 'ERROR') or obj.get('error') or (isinstance(event, str) and pattern.search(event)):
                    errors.append(safe(json.dumps({k: obj[k] for k in ('event', 'status', 'error', 'reason', 'case', 'rank') if k in obj})))
            elif pattern.search(line):
                errors.append(safe(line))
            elif re.search(r'File [\"\x27].*, line \d+', line):
                frames.append(safe(line, 240))
        errors = list(dict.fromkeys(errors))
        r['log_scan'] = dict(total_bytes=size, scanned_bytes=len(data), complete=size <= 4 * 1024 * 1024,
            matching_error_lines=len(errors), first_errors=errors[:5], last_errors=errors[-2:] if len(errors)>5 else [],
            primary_errors=[line for line in errors if re.search(r'[A-Za-z_]+Error:|\berror:',line) and 'Terminating process' not in line][:8],
            traceback_frames=list(dict.fromkeys(frames))[-8:], event_count=len(events), last_events=events[-4:])
    pids = sorted({pid for card in state['cards'] for pid in card['pids']})
    boot = next(float(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    hz = os.sysconf('SC_CLK_TCK')
    r['device_processes'] = []
    for pid in pids[:64]:
        p = Path('/proc') / str(pid)
        row = dict(pid=pid)
        try:
            stat = (p / 'stat').read_text().rsplit(')', 1)[1].split()
            argv = (p / 'cmdline').read_bytes().decode(errors='replace')
            # 仅读取选定控制键，跨区仅输出匹配布尔值，不导出其他任务环境。
            env = dict(v.split('=', 1) for v in (p / 'environ').read_bytes().decode(errors='replace').split('\0')
                       if '=' in v and v.split('=', 1)[0] in ('MASTER_ADDR', 'MASTER_PORT', 'RANK', 'WORLD_SIZE', 'DG_JIT_CACHE_DIR'))
            port = int(env['MASTER_PORT']) if env.get('MASTER_PORT', '').isdigit() else None
            base = config.get('bootstrap_port')
            row.update(parent_pid=int(stat[1]), state=stat[0], start_ticks=int(stat[19]),
                start_utc=utc(boot + int(stat[19]) / hz), argv_contains_target_run=RUN_ID in argv,
                torch_spawn=('multiprocessing.spawn' in argv or 'spawn_main' in argv),
                python_process='python' in Path(argv.split('\0')[0]).name.lower(),
                master_address_matches=env.get('MASTER_ADDR') == TARGET_MASTER,
                master_port_in_target_case_set=(port in {base+2*i+j for i in range(12) for j in (0,123)}) if isinstance(base,int) else None,
                jit_cache_contains_target_run=RUN_ID in env.get('DG_JIT_CACHE_DIR', ''),
                cwd_contains_target_run=RUN_ID in os.readlink(p / 'cwd'),
                cgroup_mentions_container='deepep-tilexr-pr3' in (p / 'cgroup').read_text())
        except (OSError, ValueError, IndexError) as error:
            row['query_error'] = type(error).__name__
        r['device_processes'].append(row)
    processes, matched, uncertain = {}, set(), False
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            pid = int(p.name)
            stat = (p / 'stat').read_text().rsplit(')', 1)[1].split()
            processes[pid] = dict(pid=pid, parent_pid=int(stat[1]), state=stat[0])
            if RUN_ID in (p / 'cmdline').read_bytes().decode(errors='replace') and pid != os.getpid():
                matched.add(pid)
        except PermissionError:
            uncertain = True
        except (OSError, ValueError, IndexError):
            pass
    for _ in range(16):
        extra = {pid for pid, row in processes.items() if row['parent_pid'] in matched} - matched
        if not extra:
            break
        matched.update(extra)
    r['target_named_processes_and_descendants'] = [processes[pid] for pid in sorted(matched)
        if pid in processes and pid not in (1, os.getpid()) and processes[pid]['state'] != 'Z'][:32]
    r['process_scan_uncertain'] = uncertain
    print(json.dumps(r), flush=True)


if __name__ == '__main__':
    main()
