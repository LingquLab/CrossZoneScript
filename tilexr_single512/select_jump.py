"""Select an idle approved pair, then copy only the exact private compiled install."""
from concurrent.futures import ThreadPoolExecutor
import base64,io,json,shlex,subprocess,time
from pathlib import Path
config=__CONFIG__
stage=Path('/dev/shm/tilexr-single512-select-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def ssh(suffix,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],**kwargs)
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(config['scan64'])+'))'
 p=ssh(suffix,'python3 -c '+shlex.quote(code)+' '+str(suffix),capture_output=True,text=True,timeout=100)
 if p.returncode:return dict(host='7.248.102.'+str(suffix),occupancy='unknown',read_exit=p.returncode)
 r=json.loads(p.stdout);r['suffix']=suffix;return r
prior=json.loads(Path('/dev/shm/tilexr-native-controller-p2plat-162582-src4-57to58-v1/result.json').read_text())
assert prior['status']=='PASS' and len(prior['cleanup'])==2 and all(r['owned_remaining']==0 for r in prior['cleanup'])
remaining=max(s.get('ended',0) for s in prior['states'])+60-time.time()
if remaining>0:time.sleep(min(remaining,60))
deadline=time.monotonic()+300
while time.monotonic()<deadline:
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(read,range(57,59)))
 ready=[]
 for row in rows:
  if row.get('occupancy')!='idle':continue
  envs=[c for c in row.get('test_containers',[]) if c.get('container')=='deepep_test' and c.get('probe_exit')==0 and c.get('sdk')=='/usr/local/Ascend/cann-9.3.0.P257' and c.get('device_nodes')==list(range(8))]
  if envs:ready.append(dict(host=row['host'],suffix=row['suffix'],port=22,container='deepep_test',python=envs[0]['executable']))
 result=dict(phase='PAIR_SELECTED' if len(ready)>=2 else 'WAITING_IDLE_WINDOW_ENDED',npu_started=False,hosts=[{k:r[k] for k in ['host','occupancy','read_exit'] if k in r} for r in rows],selected=ready[:2])
 (stage/'selection.json').write_text(json.dumps(result,indent=2))
 if len(ready)>=2:break
 time.sleep(5)
else:
 print(json.dumps(result));raise SystemExit(0)
command=shlex.join(['docker','exec','deepep_test','tar','-czf','-','-C',config['root'],'install','prepare.json','source-revision.txt'])
p=ssh(57,command,capture_output=True,timeout=60);assert p.returncode==0,'Private build bundle read failed'
bundle=p.stdout;assert len(bundle)<32*1024*1024
(stage/'bundle.tgz').write_bytes(bundle)
def deploy(node):
 code='import base64;exec(base64.b64decode('+repr(config['deploy64'])+'))'
 command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code])
 p=ssh(node['suffix'],command,input=bundle,capture_output=True,timeout=70)
 (stage/('deploy-%d.stdout.log'%node['suffix'])).write_bytes(p.stdout)
 (stage/('deploy-%d.stderr.log'%node['suffix'])).write_bytes(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode)
 return dict(node,deployment=r)
with ThreadPoolExecutor(max_workers=2) as pool:selected=list(pool.map(deploy,ready[:2]))
result.update(selected=selected,phase='PREPARED_PAIR' if all(n['deployment'].get('status')=='PREPARED' for n in selected) else 'PREPARE_FAILED')
(stage/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if result['phase']=='PREPARE_FAILED':raise SystemExit(1)
