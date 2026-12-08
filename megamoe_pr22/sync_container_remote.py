"""只向会话拥有的约定路径复制源码；不重建容器。"""
import json
from pathlib import Path
import shlex
import subprocess

root = Path(ROOT)
result = dict(host=HOST, status='failed', stage='container_source_sync', container=CONTAINER,
              container_repo=ROOT, source_copied=False, npu_workloads_started=False)
log = root / '.git/pr22-container-sync.log'
try:
    def run(argv, timeout=60, input=None):
        with log.open('ab') as handle:
            subprocess.run(argv, stdout=handle, stderr=handle, input=input, check=True, timeout=timeout)
    p = subprocess.run(['docker', 'inspect', CONTAINER], capture_output=True, timeout=15)
    assert p.returncode == 0, 'container_inspect_failed'
    info = json.loads(p.stdout)[0]
    if not info['State']['Running']:
        entrypoint = info['Config'].get('Entrypoint') or []
        command = info['Config'].get('Cmd') or []
        assert entrypoint == ['/bin/bash'] and command == ['-c', 'exec sleep infinity'], 'container_startup_changed'
        run(['docker', 'start', CONTAINER], 30)
        result['container_started'] = True
    check = r'''import json
from pathlib import Path
p = Path(ROOT)
owner = p / '.git/crosszone-session'
print('PR22_PATH_JSON=' + json.dumps(dict(exists=p.exists(), owned=owner.is_file() and owner.read_text().strip() == 'a62386d1-870f-4734-b7ad-a81765483713')))
'''
    p = subprocess.run(['docker', 'exec', CONTAINER, 'python3', '-B', '-c', 'ROOT=' + repr(ROOT) + '\n' + check], capture_output=True, timeout=20)
    assert p.returncode == 0, 'container_path_probe_failed'
    line = next(line for line in p.stdout.decode().splitlines() if line.startswith('PR22_PATH_JSON='))
    path_state = json.loads(line.split('=', 1)[1])
    if path_state['exists']:
        assert path_state['owned'], 'existing_container_source_not_owned'
    else:
        run(['docker', 'exec', CONTAINER, 'mkdir', '-p', str(root.parent)], 15)
        run(['docker', 'cp', ROOT, CONTAINER + ':' + str(root.parent)], 120)
        result['source_copied'] = True
    env_code = r'''import json, os, subprocess
from pathlib import Path
root = Path(ROOT)
assert (root / '.git/crosszone-session').read_text().strip() == 'a62386d1-870f-4734-b7ad-a81765483713'
actual = subprocess.check_output(['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip()
assert actual == REVISION
assert not subprocess.check_output(['git', '-C', ROOT, 'status', '--porcelain']).strip()
deployment = root / '.megamoe-runs/deployment'
deployment.mkdir(parents=True, exist_ok=True)
environment = deployment / 'env.sh'
environment.write_text('#!/usr/bin/env bash\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport PATH=/usr/local/python3.12.16/bin:$PATH\n', encoding='utf-8')
print('PR22_SYNC_JSON=' + json.dumps(dict(revision=actual, source_clean=True, env_file=str(environment))))
'''
    program = 'ROOT=' + repr(ROOT) + '\nREVISION=' + repr(REVISION) + '\n' + env_code
    p = subprocess.run(['docker', 'exec', CONTAINER, 'python3', '-B', '-c', program], capture_output=True, timeout=30)
    with log.open('ab') as f: f.write(p.stdout + p.stderr)
    assert p.returncode == 0, 'container_source_verify_failed'
    line = next(line for line in p.stdout.decode().splitlines() if line.startswith('PR22_SYNC_JSON='))
    result.update(json.loads(line.split('=', 1)[1]))
    result.update(status='passed', stage='container_source_ready')
except Exception as exc:
    result['error_type'] = type(exc).__name__
    result['reason'] = str(exc)[:180] if isinstance(exc, AssertionError) else 'read_host_container_sync_log'
result['log'] = str(log)
print(json.dumps(result))
