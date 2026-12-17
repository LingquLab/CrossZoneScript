"""按 run ID、私有路径和 PID 启动时间停止本次测试，并为未启动的同名运行设置停止记录。"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

config = json.loads(sys.argv[1])
run_id = config['run_id']
root = config['root']
assert root.startswith('/dev/shm/tilexr-warm20-measure80-4abdd6b8-')
assert run_id.startswith('tilexr-4abdd6b8-warm20-')


def tick(pid):
    try:
        return Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owner(pid):
    try:
        env = dict(part.split(b'=', 1) for part in Path('/proc', str(pid), 'environ').read_bytes().split(bytes([0])) if b'=' in part)
        return env.get(b'TILEXR_TEST_RUN_ID') == run_id.encode() and env.get(b'MEGAMOE_TEST_ROOT') == root.encode()
    except (OSError, ValueError):
        return False


captured = set()


def clear_owned():
    current = {int(p.name): tick(int(p.name)) for p in Path('/proc').iterdir() if p.name.isdigit() and owner(int(p.name))}
    captured.update(current)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid, start in current.items():
            if start is not None and tick(pid) == start and owner(pid):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and any(owner(pid) for pid in current):
            time.sleep(0.1)
    return [int(p.name) for p in Path('/proc').iterdir() if p.name.isdigit() and owner(int(p.name))]


remaining = clear_owned()
result = dict(host=config['node']['host'], run_id=run_id, captured=len(captured), owned_remaining=len(remaining))
if not remaining:
    code = '''import json,time
from pathlib import Path
root=Path(__ROOT__)/__NAME__
root.mkdir(exist_ok=True)
p=root/'state.json'
previous=json.loads(p.read_text()) if p.is_file() else None
changed=not previous or previous.get('status') not in ['EXITED','LAUNCH_FAILED']
if changed:
 if p.is_file():
  backup=root/'state-before-user-stop.json'
  if not backup.exists():backup.write_bytes(p.read_bytes())
 state=dict(previous or {},status='EXITED',exit=143,reason='USER_STOP_REQUESTED',user_stopped=True,run_id=__RUN_ID__,ended=time.time())
 temporary=p.with_suffix('.stop.tmp');temporary.write_text(json.dumps(state));temporary.replace(p)
(root/'user-stop.json').write_text(json.dumps(dict(reason='USER_STOP_REQUESTED',at=time.time(),run_id=__RUN_ID__)))
print(json.dumps(dict(stop_fence_installed=True,prior_state_preserved=True,state_changed=changed)))
'''.replace('__ROOT__', repr(root)).replace('__NAME__', repr(config['name'])).replace('__RUN_ID__', repr(run_id))
    node = config['node']
    p = subprocess.run(['docker', 'exec', '-i', node['container'], node['python'], '-'], input=code, capture_output=True, text=True, timeout=25)
    result['stop_fence'] = json.loads(p.stdout) if p.returncode == 0 else dict(status='UNCONFIRMED')
    # 停止记录安装后再次扫描，覆盖与停止操作同时开始启动的属主进程。
    remaining = clear_owned()
    result.update(captured=len(captured), owned_remaining=len(remaining))
print(json.dumps(result))
