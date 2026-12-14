"""Read saved prestart evidence; never signal processes or initialize NPU."""
import json
from pathlib import Path
import shutil
import subprocess

import build
from execute import WORK

TASK = 'podc-m128-prestarted-64p-bs256-wait30m-20261214'

CONTAINER = r'''import collections,json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE;node=NODE_VALUE
def read(name):
 p=folder/name
 return json.loads(p.read_text()) if p.is_file() else None
ready=[r for rank in range(node*8,(node+1)*8) if (r:=read(f'rank{rank:04d}-cpu-ready.json')) is not None]
released=[r for rank in range(node*8,(node+1)*8) if (r:=read(f'rank{rank:04d}-released.json')) is not None]
rows=[r for rank in range(node*8,(node+1)*8) if (r:=read(f'rank{rank:04d}.json')) is not None]
log=folder/f'node{node}-worker.log';errors=[]
if log.is_file():
 with log.open('rb') as handle:
  handle.seek(max(0,log.stat().st_size-65536));tail=handle.read().decode(errors='replace')
 errors=[line[-600:] for line in tail.splitlines() if any(key in line.lower() for key in ['error','exception','traceback','timeout','trap instruction'])][-6:]
print(json.dumps(dict(cpu_ready_count=len(ready),all_ready_without_npu=bool(ready) and all(r['npu_initialized'] is False for r in ready),
 released_count=len(released),first_ready_at_utc=min((r['ready_at_utc'] for r in ready),default=None),
 first_released_at_utc=min((r['released_at_utc'] for r in released),default=None),
 stage_counts=dict(collections.Counter(r['stage'] for r in rows)),pass_count=sum(bool(r.get('pass_')) for r in rows),
 rank_errors=[dict(rank=r['rank'],stage=r['stage'],error_type=r.get('error_type'),error=(r.get('error') or '')[-1400:]) for r in rows if r.get('error_type')][:2],
 abort=read('abort-request.json'),exit=read(f'node{node}-exit.json'),worker_error_lines=errors)))
'''

HOST = r'''import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE;node=NODE_VALUE;active=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in argv for name in ['worker.py','launch.py','lease.py']):active.append(dict(pid=int(path.name),process=(path/'comm').read_text().strip()))
 except OSError:pass
out=dict(active_task_processes=active)
if run:
 path=root/'results'/run/f'host-node{node}-ownership-monitor.json'
 samples=json.loads(path.read_text()) if path.is_file() else []
 alerts=[]
 for row in samples:
  if row.get('unknown_pids') or row.get('mapping_error'):
   item={k:row[k] for k in ['observed_at_utc','counts','own_pids','unknown_pids','mapping_error'] if k in row}
   item['unknown_proofs']=[p for p in row.get('proofs',[]) if p.get('classification')!='own'][:2];alerts.append(item)
 out.update(monitor_samples=len(samples),ownership_alerts=alerts[:1])
 p=subprocess.run(['docker','exec','deepep_test','python3','-B','-c',CONTAINER_VALUE],capture_output=True,text=True,timeout=20)
 out['container']=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,exit_code=p.returncode,error_tail=p.stderr[-500:])
print(json.dumps(out))
'''


def source():
    host = HOST.replace('ROOT_VALUE', repr(build.ROOT)).replace('CONTAINER_VALUE', repr(CONTAINER.replace('ROOT_VALUE', repr(build.ROOT))))
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,os,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);out=dict(observed_at_utc=datetime.now(timezone.utc).isoformat());run=None
for name in ['offline-state.json','prestart-once-receipt.json','prestart-state.json']:
 p=root/name
 if p.is_file():
  value=json.loads(p.read_text());out[name]=value
  run=value.get('run_id',run)
p=root/'resource-polls.json'
if p.is_file():out['last_resource_polls']=json.loads(p.read_text())[-3:]
holders=[];lock=pathlib.Path('/tmp/podc-m128-environment-smoke-948612e9.lock')
if lock.is_file():
 s=lock.stat()
 for line in pathlib.Path('/proc/locks').read_text().splitlines():
  fields=line.split()
  if len(fields)<6 or fields[1]=='->':continue
  identity=fields[5].split(':')
  if len(identity)==3 and int(identity[0],16)==os.major(s.st_dev) and int(identity[1],16)==os.minor(s.st_dev) and int(identity[2])==s.st_ino:holders.append(int(fields[4]))
out['controller_lock_holders']=holders;template=HOST_VALUE
def one(node):
 host='7.248.102.'+str(57+node);code=template.replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=35)
  return dict(host=host,evidence=json.loads(p.stdout)) if p.returncode==0 else dict(host=host,query_failed=True,error_tail=p.stderr[-500:])
 except (ValueError,subprocess.TimeoutExpired) as exc:return dict(host=host,query_failed=True,error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=8) as pool:out['nodes']=list(pool.map(one,range(8)))
print(json.dumps(out))
'''.replace('ROOT_VALUE', repr(build.ROOT)).replace('HOST_VALUE', repr(host))


def main():
    out = dict(stage='m128_prestart_saved_diagnostics', read_only=True, test_relaunched=False)
    ssh = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    p = subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'), '-T', '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=8', '-p', '8120', 'root@7.221.134.132', 'python3 -B -'],
        input=source(), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=70)
    out['bastion_query_exit_code'] = p.returncode
    if p.returncode == 0:
        out['saved'] = json.loads(p.stdout)
    else:
        out['bastion_query_error'] = p.stderr[-1000:]
    runs = next((path for path in Path(__file__).resolve().parents if path.name == 'runs'), None)
    execution = runs / TASK / '1' / 'execution' if runs else None
    out['bridge_capture_files'] = []
    if execution and execution.is_dir():
        for path in sorted(execution.iterdir()):
            if not path.is_file():
                continue
            item = dict(name=path.name, bytes=path.stat().st_size)
            if 'stderr' in path.name.lower():
                with path.open('rb') as handle:
                    handle.seek(max(0, path.stat().st_size-4000))
                    item['tail'] = handle.read().decode('utf-8', errors='replace')
            out['bridge_capture_files'].append(item)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / 'prestart-diagnostics.json').write_text(json.dumps(out, indent=2), encoding='utf-8')
    payload = json.dumps(out)
    assert len(payload.encode()) < 60000
    print(payload)
    return 0 if p.returncode == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
