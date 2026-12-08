"""主容器构建 native，核对 ABI，并只读测试现有 worker SSH。"""
import json
from pathlib import Path
import shlex
import subprocess
import time

result = dict(host=HOST, status='failed', stage='build_native', npu_workloads_started=False)
log = Path(ROOT) / '.git/pr22-native-build.log'
inner = r'''from concurrent.futures import ThreadPoolExecutor
import json, subprocess, time
from pathlib import Path
root = Path(ROOT)
deployment = root / '.megamoe-runs/deployment'
log = deployment / 'native-build.log'
start = time.monotonic()
with log.open('wb') as out:
    p = subprocess.run(['bash', str(root / 'scripts/package_megamoe_run.sh'), ROOT, REVISION, 'python3'], stdout=out, stderr=out, timeout=900)
report = dict(build_exit_code=p.returncode, build_seconds=time.monotonic()-start, log=str(log), npu_workloads_started=False)
if p.returncode == 0:
    snapshot = Path(log.read_text(errors='replace').strip().splitlines()[-1])
    assert snapshot.parent == root / '.megamoe-runs/code' and snapshot.is_dir()
    report['snapshot'] = str(snapshot)
    report['archive'] = str(snapshot) + '.tar.gz'
    checked = subprocess.run(['python3', '-B', '-c', 'import pathlib, deep_gemm; print(pathlib.Path(deep_gemm._C.__file__).resolve())'], cwd=snapshot, capture_output=True, timeout=45)
    report['import_exit_code'] = checked.returncode
    if checked.returncode == 0:
        report['native_path'] = checked.stdout.decode(errors='replace').strip().splitlines()[-1]
    else:
        (deployment / 'native-import.log').write_bytes(checked.stdout + checked.stderr)
def probe(host):
    argv = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4', '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, 'test -f /.dockerenv']
    try:
        p = subprocess.run(argv, capture_output=True, timeout=8)
        return dict(host=host, exit_code=p.returncode, target_is_container=p.returncode == 0)
    except Exception as exc:
        return dict(host=host, error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=7) as pool:
    report['existing_worker_ssh'] = list(pool.map(probe, HOSTS[1:]))
print('PR22_BUILD_JSON=' + json.dumps(report), flush=True)
'''
try:
    program = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, REVISION=REVISION, HOSTS=HOSTS).items()) + '\n' + inner
    command = 'source ' + shlex.quote(ROOT + '/.megamoe-runs/deployment/env.sh') + ' && python3 -B -c ' + shlex.quote(program)
    with log.open('wb') as handle:
        p = subprocess.run(['timeout', '-k', '20s', '980s', 'docker', 'exec', CONTAINER, 'bash', '--noprofile', '--norc', '-c', command], stdout=handle, stderr=handle, timeout=990)
    result['docker_exit_code'] = p.returncode
    lines = [line for line in log.read_text(errors='replace').splitlines() if line.startswith('PR22_BUILD_JSON=')]
    if lines:
        result.update(json.loads(lines[-1].split('=', 1)[1]))
    if p.returncode == 0 and result.get('build_exit_code') == 0 and result.get('import_exit_code') == 0:
        result.update(status='passed', stage='native_ready')
    else:
        result['reason'] = 'read_saved_native_build_log'
except Exception as exc:
    result['error_type'] = type(exc).__name__
    result['reason'] = 'read_saved_native_build_log'
result['host_log'] = str(log)
print(json.dumps(result))
