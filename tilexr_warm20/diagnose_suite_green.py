"""只读取本轮失败调度、controller、节点日志和归属进程，确认失败边界及清理事实。"""
import json
from pathlib import Path
import sys
import time

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, ROOT, REVISION
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

checkpoint = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(checkpoint.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
keep = ('phase', 'status', 'error', 'error_type', 'npu_started', 'selected', 'ranks_verified',
        'validation_errors', 'cleanup', 'cases', 'address_alignment_verified', 'performance_contended')
out = dict(read_only=True, new_benchmark_started=False, suite={key: suite[key] for key in
           ('phase', 'error', 'error_type', 'passed', 'pending', 'active_case', 'selected_hosts', 'npu_started') if key in suite}, cases=[])
configs = []
for case in suite['cases']:
    row = dict(name=case['name'], status=case['status'], attempts=case['attempts'])
    row['result'] = {key: case.get('result', {})[key] for key in keep if key in case.get('result', {})}
    out['cases'].append(row)
    if not case['attempts']:
        continue
    matches = sorted(Path(BASE).glob(case['name'] + '-*/config.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    if matches and matches[0].stat().st_mtime >= case['attempts'][-1]['started'] - 2:
        config = json.loads(matches[0].read_text(encoding='utf-8'))
        assert config['revision'] == REVISION and config['root'] == ROOT
        configs.append({key: config[key] for key in ('name', 'run_id', 'root', 'nodes')})
remote = '''import json,shlex,subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
configs=__CONFIGS__
records=[]
for config in configs:
 control=Path('/dev/shm')/('tilexr-native-controller-'+config['name'])
 p=control/'result.json'
 if not p.is_file():p=control/'status.json'
 saved=json.loads(p.read_text()) if p.is_file() else {}
 item=dict(name=config['name'],controller={k:saved[k] for k in __KEEP__ if k in saved},states=[{k:s[k] for k in ['status','exit','errors','closed'] if k in s} for s in saved.get('states',[])])
 lock=Path(config['root']+'-active.lock');item['active_lock']=json.loads(lock.read_text()) if lock.is_file() else None
 code="""import json
from pathlib import Path
run_id=__RUN_ID__;root=__ROOT__;name=__NAME__
owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  env=dict(x.split(b'=',1) for x in (p/'environ').read_bytes().split(bytes([0])) if b'=' in x)
  if env.get(b'TILEXR_TEST_RUN_ID')==run_id.encode() and env.get(b'MEGAMOE_TEST_ROOT')==root.encode():owned.append(int(p.name))
 except (OSError,ValueError):pass
control=Path('/dev/shm')/('tilexr-native-control-'+name)
p=control/'supervisor.log'
print(json.dumps(dict(owned_remaining=len(owned),owned_pids=owned,supervisor_log_tail=p.read_text(errors='replace').splitlines()[-12:] if p.is_file() else [])))
""".replace('__RUN_ID__',repr(config['run_id'])).replace('__ROOT__',repr(config['root'])).replace('__NAME__',repr(config['name']))
 def inspect(node):
  command='python3 -c '+shlex.quote(code)
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=25)
  try:r=json.loads(p.stdout)
  except ValueError:r=dict(read_exit=p.returncode,ownership='UNKNOWN')
  return dict(host=node['host'],**r)
 with ThreadPoolExecutor(max_workers=len(config['nodes'])) as pool:item['nodes']=list(pool.map(inspect,config['nodes']))
 records.append(item)
print(json.dumps(records))
'''.replace('__CONFIGS__', repr(configs)).replace('__KEEP__', repr(keep))
compile(remote, 'diagnose_suite_jump', 'exec')
out['controllers'] = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=100))
out['evidence_saved'] = str(checkpoint)
print(json.dumps(out))
