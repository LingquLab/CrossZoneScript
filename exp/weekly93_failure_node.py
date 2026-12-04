"""只读检查指定失败 EP64 的 rank/PID 日志、已加载库和当前占用。"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')


def clean(line):
    return '[redacted]' if re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I) else line[:500]


def tail(path, limit=2097152):
    size = path.stat().st_size
    with path.open('rb') as stream:
        stream.seek(max(0, size - limit))
        return stream.read(limit).decode(errors='replace'), size > limit


def main():
    assert RUN_ID == 'dispatch-ab-ep64-weekly93-20261205_021739'
    output = ROOT / 'run' / RUN_ID
    base = ROOT / '.exp-validation' / RUN_ID
    ranks = [json.loads(p.read_text()) for p in sorted(output.glob('rank-*.json'))]
    assert len(ranks) == 8 and all(r['run_id'] == RUN_ID for r in ranks)
    assert all(r['stage'] == 'construct_ep_buffer' and not r['samples'] for r in ranks)
    owner = json.loads((output / 'node-owner.json').read_text())
    node_result = json.loads((output / 'node-result.json').read_text())
    pids = {r['pid'] for r in ranks} | {owner['torchrun_pid']}

    def identity(pid):
        proc = Path('/proc') / str(pid)
        row = dict(pid=pid, process_present=proc.exists(), belongs_to_this_run=None)
        if proc.exists():
            try:
                command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                row.update(process_name=(proc / 'comm').read_text().strip()[:60],
                    belongs_to_this_run=RUN_ID in command or (proc / 'cwd').resolve() == base)
            except OSError:
                pass
        return row

    def occupant(device):
        result = dict(device=device, state='unknown', processes=[])
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
            raw = p.stdout.decode(errors='replace')
            active = sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', raw)})
            if p.returncode == 0:
                if active:
                    result['state'] = 'busy'
                elif re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', raw):
                    result['state'] = 'idle'
            result['processes'] = [dict(identity(pid), recorded_pid=pid in pids) for pid in active[:16]]
        except Exception as exc:
            result['error_type'] = type(exc).__name__
        return result

    logs = []
    errors = []
    for rank in ranks:
        pid, device = rank['pid'], rank['local_rank']
        roots = [('host', Path('/root/ascend/log/debug/plog')), ('host', Path('/root/ascend/log/run/plog')),
                 ('device', Path('/root/ascend/log/debug/device-' + str(device))),
                 ('device', Path('/root/ascend/log/run/device-' + str(device)))]
        for kind, root in roots:
            prefix = 'plog-' if kind == 'host' else 'device-'
            candidates = sorted(root.glob(prefix + str(pid) + '_*'))[-3:]
            for path in candidates:
                if not path.is_file():
                    continue
                raw, cut = tail(path)
                lines = raw.splitlines()
                selected = [(i, line) for i, line in enumerate(lines) if '[ERROR]' in line]
                logs.append(dict(rank=rank['rank'], kind=kind, file=path.name, truncated=cut,
                                 error_count=len(selected)))
                for i, line in selected[:3]:
                    stamp = re.search(r'2026-12-05-02:[0-9:.]+', line)
                    if stamp and not ('2026-12-05-02:17' <= stamp.group() < '2026-12-05-02:23'):
                        continue
                    errors.append(dict(rank=rank['rank'], kind=kind, timestamp=stamp.group() if stamp else '',
                        message=clean(line), context=[clean(x) for x in lines[max(0, i-1):i+3]]))
    errors.sort(key=lambda r:(r['timestamp'] or 'z', r['rank']))
    libraries = [r.get('loaded_runtime_libraries_before_ep_buffer', []) for r in ranks]
    report = dict(status='passed', inspection_complete=True, read_only=True, run_id=RUN_ID,
        ranks=[{key:r.get(key) for key in ('rank', 'pid', 'stage', 'status', 'error', 'cleanup', 'cleanup_completed')} for r in ranks],
        node_result=node_result, recorded_processes=[identity(pid) for pid in sorted(pids)],
        loaded_libraries=libraries[0], same_library_maps_all_ranks=all(row == libraries[0] for row in libraries),
        runtime_libraries_all_weekly=all(row and all(Path(lib['path']).resolve().is_relative_to(CANN.resolve()) for lib in row) for row in libraries),
        hcomm_sha256=hashlib.sha256((CANN / 'lib64/libhcomm.so').read_bytes()).hexdigest(),
        logs_scanned=logs, first_errors=errors[:20], npu_tests_restarted=False, processes_terminated=False)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        report['current_occupants'] = list(pool.map(occupant, range(8)))
    complete = all(row['state'] != 'unknown' for row in report['current_occupants'])
    report.update(status='passed' if complete else 'failed', inspection_complete=complete)
    driver = Path('/usr/local/Ascend/driver/version.info')
    report['driver_version'] = [clean(line) for line in driver.read_text(errors='replace').splitlines()
        if re.match(r'(?i)^(Version|Innerversion|package_version)=', line)][:3] if driver.is_file() else []
    (output / 'weekly93-failure-inspection.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
