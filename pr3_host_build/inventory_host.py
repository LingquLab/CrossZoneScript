"""宿主环境与资源只读清单；不使用容器、不申请锁或运行HCCL。"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

root = Path('/home/c00996840/ai/DeepGEMM-Ascend')
logs = root / 'deployments' / ('pr3-host-inspect-' + RUN_ID)
logs.mkdir(exist_ok=False)
result = dict(host=HOST, execution_context='host', log_dir=str(logs), npu_tests_run=False,
              container_commands_run=False, resource_locks_acquired=False, hccl_tests_run=False)
try:
    candidates = [shutil.which('python3'), '/usr/local/python3.12.16/bin/python3',
                  '/usr/local/bin/python3.12', '/usr/bin/python3', '/root/miniconda3/bin/python', '/opt/venv/bin/python']
    seen, environments = set(), []
    for python in candidates:
        if not python or not Path(python).is_file():
            continue
        real = str(Path(python).resolve())
        if real in seen:
            continue
        seen.add(real)
        p = subprocess.run([python, '-B', '-c', METADATA], capture_output=True, timeout=65)
        label = str(len(environments))
        (logs / ('python-' + label + '.stdout.log')).write_bytes(p.stdout)
        (logs / ('python-' + label + '.stderr.log')).write_bytes(p.stderr)
        rows = [line for line in p.stdout.decode(errors='replace').splitlines() if line.startswith('PR3_BUILD_JSON=')]
        row = dict(requested_python=python, exit_code=p.returncode)
        if p.returncode == 0 and rows:
            env = json.loads(rows[-1].split('=', 1)[1])
            env['package_locations'] = {name: item['location'] for name, item in env['packages'].items()
                                        if item and name in ('torch', 'torch-npu', 'tilelang')}
            env['packages'] = {name: item['version'] if item else None for name, item in env['packages'].items()}
            env['toolkits'] = list({item['realpath']: item for item in env['toolkits']}.values())
            env['sources'] = env['sources'][:8]
            row['environment'] = env
        environments.append(row)
    result['python_environments'] = environments

    def query(device):
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, timeout=4)
            if p.returncode:
                return dict(device=device, status='unknown', exit_code=p.returncode)
            pids = parse_pids(p.stdout.decode(), device)
            return dict(device=device, status='occupied' if pids else 'unoccupied', process_count=len(pids))
        except Exception as exc:
            return dict(device=device, status='unknown', error_type=type(exc).__name__)
    with ThreadPoolExecutor(max_workers=8) as pool:
        result['resource_snapshot'] = list(pool.map(query, range(8)))
    p = subprocess.run(['lslocks', '--json', '--output', 'PID,COMMAND,PATH'], capture_output=True, timeout=10)
    if p.returncode == 0:
        related = [row for row in json.loads(p.stdout).get('locks', []) if any(word in str(row.get('path', '')).lower()
            for word in ('npu', 'tilexr', 'deepgemm', 'megamoe'))]
        result['visible_related_file_locks'] = related[:8]
    records = []
    for parent in (root / '.megamoe-runs', root / 'results',
                   Path('/home/c00996840/ai/DeepGEMM-Ascend-public/.megamoe-runs'),
                   Path('/home/c00996840/ai/DeepGEMM-Ascend-public/results')):
        for pattern in ('*hccl*', '*/*hccl*', '*/*/*hccl*', '*qualification*', '*/*qualification*'):
            for file in parent.glob(pattern):
                if len(records) >= 8 or not file.is_file() or file.suffix not in ('.json', '.log', '.txt'):
                    continue
                records.append(dict(path=str(file), size=file.stat().st_size))
    result['hccl_record_candidates'] = records
    result['hccl_qualification_verified'] = False
    result['status'] = 'passed' if any(row.get('environment') for row in environments) else 'failed'
except Exception as exc:
    result.update(status='failed', error_type=type(exc).__name__, reason='inspect_host_task_logs')
result['snapshot_received_host_unix'] = time.time()
(logs / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result['status'] == 'passed' else 1)
