"""暂停六组矩阵，仅停止已经绑定配置的本任务进程，保留已有通过结果。"""
import base64
import json
from pathlib import Path
import sys
import time

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, ROOT, REVISION
from status_summary import summarize
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
backup = path.parent / ('state-before-user-pause-%d.json' % int(time.time()))
with backup.open('x', encoding='utf-8') as handle:
    handle.write(path.read_text(encoding='utf-8'))
suite.update(phase_before_pause=suite['phase'], phase='PAUSED_BY_USER', pause_requested_at=time.time())
temporary = path.with_suffix('.tmp')
temporary.write_text(json.dumps(suite, indent=2), encoding='utf-8')
temporary.replace(path)
configs = []
for case in suite['cases']:
    for file in Path(BASE).glob(case['name'] + '-*/config.json'):
        config = json.loads(file.read_text(encoding='utf-8'))
        assert config['revision'] == REVISION and config['root'] == ROOT
        configs.append({key: config[key] for key in ('name', 'run_id', 'root', 'nodes')})
remote = '''import json,shlex,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
configs=__CONFIGS__;stop64=__STOP64__
Path(__ROOT__+'-pause.requested').write_text(json.dumps(dict(reason='USER_STOP_REQUESTED',at=time.time())))
work=[dict(config,node=node) for config in configs for node in config['nodes']]
def stop(payload):
 node=payload['node']
 wrapper='import base64;exec(base64.b64decode('+repr(stop64)+'))'
 command='python3 -c '+shlex.quote(wrapper)+' '+shlex.quote(json.dumps(payload))
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=45)
  if p.returncode:raise ValueError('Stop command failed')
  return json.loads(p.stdout)
 except (ValueError,OSError,subprocess.TimeoutExpired):
  return dict(host=node['host'],run_id=payload['run_id'],owned_remaining=None,status='UNCONFIRMED')
with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(stop,work))
print(json.dumps(dict(stop_requested=True,owned_remaining_confirmed=all(row.get('owned_remaining')==0 and row.get('stop_fence',{}).get('stop_fence_installed') for row in rows),nodes=rows)))
'''.replace('__CONFIGS__', repr(configs)).replace('__ROOT__', repr(ROOT)).replace('__STOP64__', repr(base64.b64encode((folder / 'stop_node.py').read_bytes()).decode()))
compile(remote, 'pause_suite_jump', 'exec')
try:
    receipt = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=150))
except Exception as exc:
    receipt = dict(stop_requested=True, owned_remaining_confirmed=False, error=str(exc)[:250])
suite['pause_receipt'] = receipt
temporary.write_text(json.dumps(suite, indent=2), encoding='utf-8')
temporary.replace(path)
out = dict(paused=True, new_benchmark_started=False, owned_remaining_confirmed=receipt['owned_remaining_confirmed'],
           stopped_processes=sum(row.get('captured', 0) for row in receipt.get('nodes', [])),
           states=summarize(suite), evidence_saved=str(path))
if 'error' in receipt:
    out['error'] = receipt['error']
text = json.dumps(out, separators=(',', ':'))
assert len(text.encode()) < 4000
print(text)
