"""只读恢复同 pod EP16 已保存的执行状态与有界错误摘要，不启动任何测试。"""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).parent.parent/'ep16_smoke'))
from auth import run_jump

remote = '''import json,shlex,subprocess,time
from pathlib import Path
stage=Path('/dev/shm/gemm-ep16-burst60-4abdd6b8-run-v1')
result=dict(read_only=True,new_benchmark_started=False)
prepare=Path('/dev/shm/gemm-ep16-burst60-prepare-4abdd6b8-v1')
prepared=prepare/'prepared.json'
if prepared.exists():
 data=json.loads(prepared.read_text())
 result['preparation']={k:data[k] for k in ['status','revision','eligible_pods','npu_started'] if k in data}
 result['preparation']['nodes']=[{k:n[k] for k in ['host','ready16','preflight_exit','errors','error','root'] if k in n} for n in data.get('nodes',[])]
else:
 result['preparation']=dict(exists=False,directory_exists=prepare.exists())
 result['preparation']['logs']=[]
 for p in sorted(prepare.glob('node-*.stderr.log')):
  result['preparation']['logs'].append(dict(name=p.name,tail=[s[:450] for s in p.read_text(errors='replace').splitlines()[-5:]]))
p=stage/'result.json'
if not p.exists():p=stage/'status.json'
if p.exists():
 r=json.loads(p.read_text());result['controller']={k:v for k,v in r.items() if k not in ['states','verification','occupancy','launch']}
 result['controller']['checkpoint_age_seconds']=round(time.time()-p.stat().st_mtime,1)
 result['controller']['states']=[{k:s[k] for k in ['status','exit','errors','host','error'] if k in s} for s in r.get('states',[])]
 result['controller']['verification']=[{k:v[k] for k in ['verified','verified_ranks','validation_error'] if k in v} for v in r.get('verification',[])]
selected=stage/'selected.json'
if selected.exists():
 config=json.loads(selected.read_text());result['selected']=[dict(host=n['host'],pod=n['pod'],container=n['container']) for n in config['nodes']]
 result['nodes']=[]
 for node in config['nodes']:
  code="""import json
from pathlib import Path
root=Path(ROOT)/'ep16';name=NAME
result=dict(output_exists=(root/name).exists(),state_exists=(root/(name+'-state.json')).exists())
p=root/(name+'-state.json')
if p.exists():result['state']=json.loads(p.read_text())
log=root/'logs'/(name+'.log')
if log.exists():
 lines=log.read_text(errors='replace').splitlines()
 selected=[s[:450] for s in lines if any(w in s for w in ['Traceback','Error','error:','AssertionError','failed','SIGTERM','ModuleNotFoundError'])]
 result['log']=dict(bytes=log.stat().st_size,first_errors=selected[:8],last_errors=selected[-5:],tail=[s[:350] for s in lines[-8:]])
print(json.dumps(result))
""".replace('ROOT',repr(node['root'])).replace('NAME',repr(config['output_name']))
  command=shlex.join(['docker','exec',node['container'],node['python'],'-c',code])
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=30)
  try:row=json.loads(p.stdout)
  except ValueError:row=dict(read_exit=p.returncode)
  row['host']=node['host']
  launch_code='import json;from pathlib import Path;p=Path('+repr('/dev/shm/'+config['run_id']+'-control/supervisor.log')+');print(json.dumps(dict(exists=p.exists(),tail=[s[:500] for s in p.read_text(errors="replace").splitlines()[-12:]] if p.exists() else [])))'
  launch=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],'python3 -c '+shlex.quote(launch_code)],capture_output=True,text=True,timeout=25)
  if launch.returncode==0:row['launcher']=json.loads(launch.stdout)
  result['nodes'].append(row)
print(json.dumps(result))
'''
compile(remote,'read-gemm-samepod-state','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=130))
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-burst60-20261216')
path=base/'observation-v1.json';path.write_text(json.dumps(result,indent=2),encoding='utf-8')
result['evidence_saved']=str(path);print(json.dumps(result))
