"""仅在外部占用中止且归属清理已确认时恢复待测矩阵，保留已通过项和原始失败记录。"""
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
base = Path(BASE)
path = base / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION and suite['phase'] == 'STOPPED_AFTER_FAILURE'
failed = [case for case in suite['cases'] if case['status'] == 'NOT_PASS']
assert failed and not any(case['status'] == 'RUNNING' for case in suite['cases'])
configs = []
for case in failed:
    result = case['result']
    assert result['phase'] == 'EXTERNAL_OCCUPANCY_OR_UNKNOWN'
    assert result['cleanup'] and all(row['owned_remaining'] == 0 for row in result['cleanup'])
    directory = Path(result['evidence_saved']).parent
    config = json.loads((directory / 'config.json').read_text(encoding='utf-8'))
    assert config['revision'] == REVISION and config['root'] == ROOT
    configs.append({key: config[key] for key in ('name', 'run_id', 'root', 'nodes')})
remote = '''import base64,json,shlex,subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
configs=__CONFIGS__;probe64=__PROBE64__
assert not Path(__ROOT__+'-active.lock').exists(),'Active deployment lock is still present'
rows=[]
for config in configs:
 p=Path('/dev/shm')/('tilexr-native-controller-'+config['name'])/'result.json'
 r=json.loads(p.read_text())
 interference=r.get('latest_interference',[])
 external_confirmed=bool(interference) and all(node.get('known') for node in interference) and any(node.get('foreign') for node in interference)
 def inspect(node):
  payload=dict(config,node=node)
  wrapper='import base64;exec(base64.b64decode('+repr(probe64)+'))'
  command='python3 -c '+shlex.quote(wrapper)+' '+shlex.quote(json.dumps(payload))
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=40)
  assert p.returncode==0,'Owned process/log inspection failed'
  return json.loads(p.stdout)
 with ThreadPoolExecutor(max_workers=len(config['nodes'])) as pool:nodes=list(pool.map(inspect,config['nodes']))
 clear=external_confirmed and all(node['owned_remaining']==0 and node['log_error_count']==0 for node in nodes)
 rows.append(dict(name=config['name'],external_occupancy_confirmed=external_confirmed,interference=[dict(known=n.get('known'),foreign=n.get('foreign',[])) for n in interference],nodes=nodes,clear_to_resume=clear))
print(json.dumps(dict(read_only=True,clear_to_resume=all(row['clear_to_resume'] for row in rows),cases=rows)))
'''.replace('__CONFIGS__', repr(configs)).replace('__ROOT__', repr(ROOT)).replace('__PROBE64__', repr(base64.b64encode((folder / 'resume_guard_node.py').read_bytes()).decode()))
compile(remote, 'resume_guard_jump', 'exec')
guard = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=120))
guard_path = path.parent / ('resume-guard-' + uuid.uuid4().hex[:8] + '.json')
guard_path.write_text(json.dumps(guard, indent=2), encoding='utf-8')
if not guard['clear_to_resume']:
    blocked = dict(phase='RESUME_BLOCKED', npu_started=False, guard=guard, evidence_saved=str(guard_path))
    print(json.dumps(blocked))
    raise SystemExit(json.dumps(blocked))
backup = path.parent / ('state-before-resume-' + uuid.uuid4().hex[:8] + '.json')
with backup.open('x', encoding='utf-8') as handle:
    handle.write(path.read_text(encoding='utf-8'))
for case in failed:
    case['status'] = 'PENDING'
    case['resume_reason'] = 'Confirmed external occupancy; no additional payload/runtime errors; owned_remaining=0'
suite.update(phase='WAITING_IDLE_WINDOW_ENDED', resume_guard=str(guard_path), preserved_checkpoint=str(backup), resumed_at=time.time())
temporary = path.with_suffix('.tmp')
temporary.write_text(json.dumps(suite, indent=2), encoding='utf-8')
temporary.replace(path)
sys.argv = [str(folder / 'run_suite_green.py'), '--args-file', str(args_path)]
runpy.run_path(str(folder / 'run_suite_green.py'), run_name='__main__')
