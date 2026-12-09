"""Launch one pinned planning case on both hosts after read-only occupancy checks; never clean external jobs."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
state=json.loads(Path('single-active-state.json').read_text())
assert all(r['exit']==0 for r in state['results'])
bs=cfg['bs'];assert bs in (32,64,128,256)
mode=cfg['profile_mode'];assert mode in ('full','core-total')
attempt=cfg.get('attempt',1)
assert type(attempt) is int and attempt>=1
recover=cfg.get('recover',False)
port_base=cfg.get('port_base',22000)
assert type(port_base) is int and 1024<=port_base<=61000
recovery_number=cfg.get('recovery_number',1)
recovery_tag='recover' if recovery_number==1 else f'recover{recovery_number}'
suffix=f'-{recovery_tag}-attempt{attempt}' if recover else '' if attempt==1 else f'-attempt{attempt}'
receipt=Path(f'single-bs{bs}{suffix}-execution.json')
assert not receipt.exists(),'Inspect existing receipt instead of replaying'
inventory=json.loads(Path(__file__).with_name('planning_env_list.json').read_text())
assert inventory['version']==1 and inventory['defaults']['devices']==list(range(16))
hosts=tuple(row['host'] for row in inventory['environments'])
assert set(hosts)==set(state['hosts'])
script=Path(__file__).with_name('planning_remote_case.py').read_text()
remote='''. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
root=$1
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:${LD_LIBRARY_PATH:-}"
python3 - "$@" <<'REMOTE_PY'
'''+script+'\nREMOTE_PY\n'
record={'revision':state['revision'],'bs':bs,'status':'RUNNING','attempt':attempt,'hosts':state['hosts']}
receipt.write_text(json.dumps(record),encoding='utf-8')
probe_code=r"""import concurrent.futures,json,re,subprocess

def probe(i):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
 return {'device':i,'state':'idle' if p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(i)+r'\b',p.stdout) and 'No process in device.' in p.stdout else 'busy_or_unknown','detail':p.stdout.strip()[:500],'error':p.stderr.strip()[:200]}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool: rows=list(pool.map(probe,range(16)))
print(json.dumps(rows,separators=(',',':')))
"""
def occupancy(host):
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'python3 -'],input=probe_code.encode(),capture_output=True,timeout=25)
 return {'host':host,'devices':json.loads(p.stdout) if p.returncode==0 else [],'exit':p.returncode}
if not recover:
 deadline=time.monotonic()+120
 while True:
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
   devices=list(pool.map(occupancy,hosts))
  record['occupancy']=devices
  receipt.write_text(json.dumps(record),encoding='utf-8')
  if all(r['exit']==0 and len(r['devices'])==16 and all(d['state']=='idle' for d in r['devices']) for r in devices): break
  if time.monotonic()>=deadline:
   record['status']='BLOCKED'
   receipt.write_text(json.dumps(record),encoding='utf-8')
   print(json.dumps(record,separators=(',',':')))
   raise SystemExit(1)
  time.sleep(5)
def run(item):
    index,host=item;root=state['hosts'][host]['root']
    p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,
                      f'bash -s -- {root} {index} {bs} '+state['revision']+' '+str(attempt)+(' recover' if recover else ' run')+' '+str(port_base)+' '+mode+' '+state.get('test_harness_revision',state['revision'])],input=remote.encode('utf-8'),capture_output=True,timeout=850)
    Path(f'single-bs{bs}{suffix}-host{index}.stdout').write_bytes(p.stdout)
    Path(f'single-bs{bs}{suffix}-host{index}.stderr').write_bytes(p.stderr)
    return {'host':host,'exit':p.returncode,'summary':json.loads(p.stdout) if p.returncode==0 else {'error':p.stderr.decode('utf-8',errors='replace')[-500:]}}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(run,enumerate(hosts)))
record.update(status='EXITED',results=results)
receipt.write_text(json.dumps(record),encoding='utf-8')
if all(r['exit']==0 for r in results):
    Path(f'single-bs{bs}-success.json').write_text(json.dumps(record),encoding='utf-8')
print(json.dumps(record,separators=(',',':')))
assert all(r['exit']==0 for r in results),'Inspect saved case evidence before retrying'
