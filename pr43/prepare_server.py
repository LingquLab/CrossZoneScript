"""Container-side CPU-only build; called before any resource polling."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

CFG = {}
root, task = Path(CFG['root']), Path(CFG['task'])
repo = root / 'DeepGEMM-host-repair'
log = task / 'host-build.log'
result = {'stage': 'host_build', 'pass_': False, 'commit': CFG['commit'], 'npu_initialized': False,
          'npu_operator_launched': False, 'pr_source_modified': False, 'host_build_log': str(log)}
start = time.monotonic()
try:
    assert hashlib.sha256((task / 'source.bundle').read_bytes()).hexdigest() == CFG['bundle_sha256']
    subprocess.run(['git', '-C', str(repo), 'fetch', str(task / 'source.bundle'), CFG['commit']],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    for name in ('third-party/deep-jit', 'third-party/magic_enum'):
        pin = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', CFG['commit'] + ':' + name], text=True).strip()
        subprocess.run(['git', '-C', str(repo / name), 'cat-file', '-e', pin + '^{commit}'], check=True, timeout=10)
    env = os.environ.copy()
    env.update({'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.autocrlf', 'GIT_CONFIG_VALUE_0': 'false', 'MAX_JOBS': '8'})
    cmd = '. ' + shlex.quote(str(root / 'runtime-env.sh')) + ' >/dev/null 2>&1 && ' + shlex.join([
        'bash', str(repo / 'scripts/package_megamoe_run.sh'), str(repo), CFG['commit'],
        str(root / 'env/bin/python'), str(root / 'package-cache')])
    with log.open('w') as out:
        completed = subprocess.run(['bash', '-c', cmd], env=env, stdout=out, stderr=subprocess.STDOUT, timeout=480)
    assert completed.returncode == 0, 'Host build failed'
    snapshot = Path(log.read_text(errors='replace').splitlines()[-1].strip())
    assert snapshot.name.startswith(CFG['commit'] + '-')
    target = task / 'snapshot'
    shutil.copytree(snapshot, target, dirs_exist_ok=True)
    for name, expected in CFG['contracts'].items():
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == expected, name
    native = next((target / 'deep_gemm').glob('_C*.so'))
    result.update(snapshot=str(target), native_sha256=hashlib.sha256(native.read_bytes()).hexdigest())
    result['stage'] = 'offline_device_build'
    sys.path.insert(0, str(task))
    from offline_cache import prepare
    ready = prepare(task, '/usr/local/Ascend/cann-9.3.0')
    result['prepared_cache'] = ready
    archive = task.parent / 'pr43-44dfea9-prepared.tar.gz'
    with tarfile.open(archive, 'w:gz') as out:
        for name in ('snapshot', 'jit', 'offline_cache.py', 'cache_tools.py'):
            out.add(task / name, arcname=name, recursive=True)
    result.update(stage='host_and_offline_device_ready', pass_=True, archive=str(archive),
                  archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), archive_bytes=archive.stat().st_size)
except Exception as exc:
    result.update(error_type=type(exc).__name__, error=str(exc)[:1000])
    errors = []
    for path in [log, *sorted((task / 'jit').glob('offline-*/build.log'))]:
        if path.is_file():
            errors.extend(line[:900] for line in path.read_text(errors='replace').splitlines()
                          if any(word in line for word in ('fatal error:', 'error:', 'RuntimeError:', 'AssertionError')))
    result['first_errors'] = errors[:8]
result['seconds'] = round(time.monotonic() - start, 3)
(task / 'build-result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
