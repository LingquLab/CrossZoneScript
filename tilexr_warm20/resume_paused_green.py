"""用户恢复后确认前次清理和无活动 controller，解除本部署暂停并只运行待测场景。"""
import argparse
import base64
import json
from pathlib import Path
import runpy
import sys
import time
import uuid

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, ROOT, REVISION
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
args_path = parser.parse_args().args_file
args = json.loads(args_path.read_text())
assert args.get('execute') is True
path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION and suite['phase'] == 'PAUSED_BY_USER'
assert suite.get('pause_receipt', {}).get('owned_remaining_confirmed') is True
assert all(case['status'] in ('PASS', 'PENDING') for case in suite['cases'])
configs = []
for case in suite['cases']:
    for file in Path(BASE).glob(case['name'] + '-*/config.json'):
        config = json.loads(file.read_text(encoding='utf-8'))
        assert config['root'] == ROOT and config['revision'] == REVISION
        configs.append({key: config[key] for key in ('name', 'run_id', 'root', 'nodes')})
remote = '''import json,shlex,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root=__ROOT__;configs=__CONFIGS__;probe64=__PROBE64__
assert not Path(root+'-active.lock').exists(),'An active controller must be inspected before resuming'
work=[dict(config,node=node) for config in configs for node in config['nodes']]
def inspect(payload):
 node=payload['node']
 wrapper='import base64;exec(base64.b64decode('+repr(probe64)+'))'
 command='python3 -c '+shlex.quote(wrapper)+' '+shlex.quote(json.dumps(payload))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=40)
 assert p.returncode==0,'Previous run ownership query failed'
 row=json.loads(p.stdout)
 assert row['owned_remaining']==0,'A previous run still has owned processes'
 return dict(host=node['host'],run_id=payload['run_id'],owned_remaining=0)
with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(inspect,work))
marker=Path(root+'-pause.requested')
if marker.exists():
 assert json.loads(marker.read_text())['reason']=='USER_STOP_REQUESTED'
 marker.unlink()
print(json.dumps(dict(resume_ready=True,previous_owned_remaining=0,pause_removed=True,checked_at=time.time(),nodes=rows)))
'''.replace('__ROOT__', repr(ROOT)).replace('__CONFIGS__', repr(configs)).replace('__PROBE64__', repr(base64.b64encode((folder / 'resume_guard_node.py').read_bytes()).decode()))
compile(remote, 'resume_paused_jump', 'exec')
try:
    receipt = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=150))
except Exception as exc:
    raise SystemExit(json.dumps(dict(phase='RESUME_NOT_CONFIRMED', npu_started=False, error=str(exc)[:400])))
assert receipt['resume_ready'] and receipt['previous_owned_remaining'] == 0
backup = path.parent / ('state-before-authorized-resume-' + uuid.uuid4().hex[:8] + '.json')
with backup.open('x', encoding='utf-8') as handle:
    handle.write(path.read_text(encoding='utf-8'))
suite.update(phase='WAITING_IDLE_WINDOW_ENDED', user_resumed_at=time.time(), resume_readiness=receipt,
             preserved_checkpoint=str(backup))
for key in ('error', 'error_type', 'active_case', 'selected_hosts'):
    suite.pop(key, None)
temporary = path.with_suffix('.tmp')
temporary.write_text(json.dumps(suite, indent=2), encoding='utf-8')
temporary.replace(path)
sys.argv = [str(folder / 'run_suite_green.py'), '--args-file', str(args_path)]
runpy.run_path(str(folder / 'run_suite_green.py'), run_name='__main__')
