"""固定BS64 B1日志细节及NPU占用PID归属；只读，不启动NPU或终止进程。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import types

RUN_ID = 'ep64-perf-full-urma6p2-B1-d8e0646ba0'
IMAGE = 'sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e'


def safe(line, limit=420):
    line = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', str(line))
    if re.search(r'(?i)authorization|bearer\s|password|secret|api[_-]?key|access[_-]?token', line):
        return '[sensitive diagnostic line omitted]'
    return ''.join(c for c in line if c.isprintable())[:limit]


def container_identity():
    cmd = ['/usr/bin/runc', '--root', '/run/pr3-portable-state', 'state', 'deepep-tilexr-pr3']
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
    if result.returncode == 0:
        info = json.loads(result.stdout)
        spec = json.loads((Path(info['bundle']) / 'config.json').read_text())
        assert info['status'] == 'running' and spec['annotations']['pr3.image'] == IMAGE
        assert spec['annotations']['pr3.host'] == HOST
        return int(info['pid']), 'runc'
    result = subprocess.run(['docker', 'container', 'inspect', 'deepep-tilexr-pr3'],
        capture_output=True, text=True, timeout=12)
    assert result.returncode == 0, 'target container identity unavailable'
    info = json.loads(result.stdout)[0]
    assert info['State']['Running'] and info['Image'] == IMAGE and info['Name'] == '/deepep-tilexr-pr3'
    return int(info['State']['Pid']), 'docker'


def main():
    root = Path('/run/deepep-tilexr-pr3/out') / RUN_ID
    config = json.loads((root / 'config.json').read_text())
    assert config['run_id'] == RUN_ID and config['host'] == HOST
    assert config['backend'] == 'tilexr' and config['transport'] == 'urma6p2' and config['batches'] == [64]
    result_path = root / 'result.json'
    result = json.loads(result_path.read_text())
    log = root / 'worker.log'
    assert log.stat().st_size <= 4 * 1024 * 1024, 'bounded log read exceeded'
    lines = log.read_text(errors='replace').splitlines()
    clean = [re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', line).strip() for line in lines]
    error_pids = {int(pid) for line in clean for pid in re.findall(r'PID:\s*(\d+)', line)}
    detail = re.compile(r'(?i)aicore.*(exception|error|failed)|aiv.*exception|mte.*(error|exception)|vector.*(error|exception)|'
        r'illegal.*(addr|memory)|out.of.range|task.*timeout|execution.*timeout|error info|fault kernel|'
        r'fftsplus|error_mask|error code.*0x|core id|task id|errcode.*0x|pc current|pc start|exception.*dump')
    details = list(dict.fromkeys(safe(line) for line in clean if detail.search(line)
        and (line.startswith('[') or re.match(r'(?i)^(error|exception|core|fault|task)', line))))
    kernels = list(dict.fromkeys(match for line in clean for match in
        re.findall(r'(?i)kernel[_ ]?name\s*[:=]\s*([A-Za-z0-9_.:-]{1,160})', line)))
    resources = types.ModuleType('resources')
    exec(compile(RESOURCE_CODE, 'resource-probe', 'exec'), resources.__dict__)
    snapshot = resources.snapshot()
    init, runtime = container_identity()
    target_ns = os.readlink(Path('/proc') / str(init) / 'ns/pid')
    target_group = (Path('/proc') / str(init) / 'cgroup').read_text()
    boot = next(float(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    hz = os.sysconf('SC_CLK_TCK')
    started, ended = (root / 'config.json').stat().st_mtime, result_path.stat().st_mtime
    pids = sorted({pid for card in snapshot['cards'] for pid in card['pids']})
    rows = []
    for pid in pids[:64]:
        proc = Path('/proc') / str(pid)
        row = dict(pid=pid)
        try:
            stat = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
            argv = (proc / 'cmdline').read_bytes().decode(errors='replace')
            status = (proc / 'status').read_text()
            match = re.search(r'^NSpid:\s*(.*)$', status, re.M)
            nspids = [int(value) for value in match[1].split()] if match else []
            start = boot + int(stat[19]) / hz
            env = dict(value.split('=', 1) for value in (proc / 'environ').read_bytes().decode(errors='replace').split('\0')
                if '=' in value and value.split('=', 1)[0] in ('MASTER_ADDR', 'MASTER_PORT'))
            port = int(env['MASTER_PORT']) if env.get('MASTER_PORT', '').isdigit() else None
            row.update(parent_pid=int(stat[1]), state=stat[0],
                executable_basename=safe(Path(argv.split('\0')[0]).name, 100),
                script_basenames=[Path(value).name[:100] for value in argv.split('\0') if re.fullmatch(r'[A-Za-z0-9_./-]+\.py', value)][:2],
                nspids=nspids, start_utc=datetime.datetime.fromtimestamp(start, datetime.timezone.utc).isoformat(),
                started_during_window=started <= start <= ended,
                same_pid_namespace_as_target=os.readlink(proc / 'ns/pid') == target_ns,
                same_cgroup_as_target=(proc / 'cgroup').read_text() == target_group,
                innermost_pid_in_failed_log=bool(nspids) and nspids[-1] in error_pids,
                argv_contains_run=RUN_ID in argv,
                master_address_matches=env.get('MASTER_ADDR') == config['hosts'][0],
                master_port_in_target_set=port in {config['bootstrap_port'] + 2 * i + j for i in range(2) for j in (0, 123)})
        except (OSError, ValueError, IndexError) as error:
            row['query_error'] = type(error).__name__
        rows.append(row)
    report = dict(host=HOST, status='queried', run_id=RUN_ID, read_only=True, npu_workloads_started=False,
        log_bytes=log.stat().st_size, log_scan_complete=True, observed_error_pid_count=len(error_pids),
        detail_match_count=len(details), first_device_details=details[:4], kernel_names=kernels[:4],
        result_exit_code=result['exit_code'], cleanup_confirmed=result['cleanup_confirmed'],
        resource_all_idle=snapshot['all_idle'], controller_count=len(snapshot['controller_pids']),
        controller_scan_uncertain=snapshot['controller_scan_uncertain'],
        verified_target_container_runtime=runtime, device_process_count=len(pids), device_processes=rows)
    if HOST == '7.248.102.57':
        source = Path('/proc') / str(init) / 'root/run/pr3-ep32-build/source/tests/megamoe_tilexr_dispatch.py'
        assert source.is_file(), 'target Python source unavailable'
        raw = source.read_bytes()
        text = raw.decode('utf-8')
        excerpt = text.splitlines()[209:216]
        report['deployed_test_source'] = dict(sha256=hashlib.sha256(raw).hexdigest(),
            failure_line=213, line210_to216=[safe(line, 240) for line in excerpt])
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
