"""Run one supported BS/full case on the authorized pair, after common-object binding and authorized cleanup."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shlex
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
bs=cfg.get('bs',32);assert bs in (32,64,128,256)
namespace=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(namespace))
state=json.loads((namespace/'prepare-state.json').read_text())
binding=json.loads((namespace/'device-binding.json').read_text())
assert state['status']=='EXITED' and binding['revision']==state['revision'] and binding['matching_device_binaries']
assert cfg.get('clear_occupancy_authorized') is True
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
hosts=[r['host'] for r in inventory['environments']];assert list(state['hosts'])==hosts
attempt=cfg.get('attempt',1);assert type(attempt) is int and attempt>=1
receipt=namespace/('bs'+str(bs)+'-attempt'+str(attempt)+'-execution.json')
assert not receipt.exists(),'Inspect retained attempt and logs before repeating'
record=dict(revision=state['revision'],bs=bs,profile_mode='full',attempt=attempt,status='RUNNING',stage='cleanup',hosts=state['hosts'])
def save():receipt.write_text(json.dumps(record,indent=2),encoding='utf-8')
save()
cleanup=Path(__file__).with_name('cleanup_remote.py').read_bytes()
def clean(host):
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
  'python3 - '+shlex.quote(json.dumps(inventory['defaults']['devices']))],input=cleanup,capture_output=True,timeout=70)
 evidence=json.loads(p.stdout) if p.stdout else {}
 (namespace/('cleanup-bs'+str(bs)+'-'+host+'-attempt'+str(attempt)+'.json')).write_text(json.dumps(dict(exit=p.returncode,evidence=evidence,
  stderr=p.stderr.decode(errors='replace')),indent=2),encoding='utf-8')
 return dict(host=host,exit=p.returncode,terminated=evidence.get('terminated',[]),forced=evidence.get('forced',[]),idle=evidence.get('idle',False))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: cleared=list(pool.map(clean,hosts))
record['cleanup']=cleared;save()
assert all(r['exit']==0 and r['idle'] for r in cleared),'Cleanup did not establish idle devices'
probe='''import json,subprocess\np=subprocess.run(['ss','-H','-tan'],capture_output=True,text=True,timeout=10)\nassert p.returncode==0\nprint(json.dumps(p.stdout.splitlines()))\n'''
occupied=set()
for host in hosts:
 p=subprocess.run(['ssh','-o','BatchMode=yes','root@'+host,'python3 -'],input=probe.encode(),capture_output=True,timeout=20)
 assert p.returncode==0,'Port probe failed'
 for line in json.loads(p.stdout):
  occupied.update(int(n) for n in re.findall(r':(\d+)\b',line))
port=next((base for base in (8000,11000,14000,17000,20000,23000) if not any(base<=n<=base+2050 for n in occupied)),None)
assert port is not None,'No free bounded bootstrap group'
record.update(stage='run',bootstrap_port=port);save()
remote=Path(__file__).with_name('remote_case.py').read_text()
wrapper='''. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
root=$1
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:${LD_LIBRARY_PATH:-}"
python3 - "$@" <<'REMOTE_PY'
'''+remote+'\nREMOTE_PY\n'
def run(item):
 index,host=item;root=state['hosts'][host]['root']
 command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
  'bash -s -- '+root+' '+str(index)+' '+str(bs)+' '+state['revision']+' '+str(attempt)+' run '+str(port)+' full '+state['revision']+' '+hosts[0]+' '+str(int(cfg.get('verify_control_cq_tail',False))) ]
 p=subprocess.run(command,input=wrapper.encode(),capture_output=True,timeout=850)
 (namespace/('bs'+str(bs)+'-host'+str(index)+'-attempt'+str(attempt)+'.stdout')).write_bytes(p.stdout)
 (namespace/('bs'+str(bs)+'-host'+str(index)+'-attempt'+str(attempt)+'.stderr')).write_bytes(p.stderr)
 summary=json.loads(p.stdout) if p.returncode==0 else dict(error='Read retained controller and worker diagnostics')
 return dict(host=host,exit=p.returncode,summary=summary)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(run,enumerate(hosts)))
record.update(stage='complete' if all(r['exit']==0 for r in results) else 'FAILED',status='EXITED',results=results);save()
if all(r['exit']==0 for r in results):(namespace/('bs'+str(bs)+'-success.json')).write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps(record,separators=(',',':')))
assert all(r['exit']==0 for r in results),'Read saved evidence before any retry'
