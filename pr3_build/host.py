"""宿主执行容器静态检查；输入由会话固定脚本提供。"""
import json
from pathlib import Path
import subprocess

root = Path('/home/c00996840/ai/DeepGEMM-Ascend')
log_dir = root / 'deployments' / ('pr3-container-' + RUN_ID)
log_dir.mkdir(parents=True, exist_ok=False)
result = dict(host=HOST, phase=PHASE, log_dir=str(log_dir), npu_tests_run=False, containers=[])
try:
    queried = subprocess.run(['docker', 'ps', '-a', '--filter', 'name=deepep_test', '--format', '{{.Names}}'],
                             capture_output=True, timeout=15, check=True)
    names = queried.stdout.decode().splitlines()
    assert len(names) <= 16, 'too_many_containers'
    for name in names:
        assert name.startswith('deepep_test'), 'unexpected_container_name'
        inspected = subprocess.run(['docker', 'inspect', name], capture_output=True, timeout=15, check=True)
        info = json.loads(inspected.stdout)[0]
        row = dict(name=name, running=bool(info['State']['Running']))
        if not row['running']:
            row['status'] = 'skipped_stopped'
        else:
            p = subprocess.run(['timeout', '-k', '5s', '65s', 'docker', 'exec', '-i', name, 'python3', '-B', '-'],
                               input=INNER.encode(), capture_output=True, timeout=75)
            (log_dir / (name + '.stdout.log')).write_bytes(p.stdout)
            (log_dir / (name + '.stderr.log')).write_bytes(p.stderr)
            row['exit_code'] = p.returncode
            lines = [line for line in p.stdout.decode(errors='replace').splitlines() if line.startswith('PR3_BUILD_JSON=')]
            if lines and p.returncode == 0:
                row['environment'] = json.loads(lines[-1].split('=', 1)[1])
                row['status'] = 'passed'
            else:
                row['status'] = 'failed'
        result['containers'].append(row)
    running = [row for row in result['containers'] if row['running']]
    result['status'] = 'passed' if running and all(row['status'] == 'passed' for row in running) else 'failed'
except Exception as exc:
    result.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_task_local_logs')
(log_dir / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result['status'] == 'passed' else 1)
