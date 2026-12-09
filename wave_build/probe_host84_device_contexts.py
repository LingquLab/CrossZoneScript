"""One bounded device-context probe, only after two all-device idle snapshots."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import concurrent.futures,json,shlex,subprocess,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-host84-context-probe-v1');assert not root.exists(),'Inspect prior probe; do not replay';root.mkdir()
r=dict(host='90.90.93.84',status='CHECKING_IDLE',device_launch=False,kind='device_context_only',checks=[])
def save():(root/'receipt.json').write_text(json.dumps(r,indent=2))
for i in range(2):
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3);d=json.loads(q.stdout)['environments'][0]
 if d['status']!='idle':
  r.update(status='WAITING_FOR_IDLE',busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle']);save();print(json.dumps(r));raise SystemExit(1)
 if i==0:time.sleep(5)
build=Path('/root/deepep-build-validation/ep16-wave-p4a-780f97e-host84-build-v1');p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text());assert p['status']=='PREPARED'
py=p['runtimes']['wave']['python']
# No HCCL, SHMEM or Combine launch. Only select a card, create one scalar, sync.
def probe(device):
 code='import json,torch,torch_npu;torch.npu.set_device('+str(device)+');x=torch.zeros(1,device="npu");torch.npu.synchronize();print(json.dumps(dict(device='+str(device)+',status="PASS")))'
 prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
 try:
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([py,'-c',code])],capture_output=True,text=True,timeout=120,cwd=root)
  (root/(str(device)+'.stdout.log')).write_text(q.stdout);(root/(str(device)+'.stderr.log')).write_text(q.stderr)
  errors=[x[:240] for x in q.stderr.splitlines() if any(k in x for k in ['RuntimeError:','error code','Failed to start'])][:1]
  return dict(device=device,status='PASS' if q.returncode==0 else 'FAIL',exit_code=q.returncode,errors=errors)
 except subprocess.TimeoutExpired as exc:
  (root/(str(device)+'.timeout.log')).write_bytes((exc.stderr or b'') if isinstance(exc.stderr,bytes) else (exc.stderr or '').encode())
  return dict(device=device,status='TIMEOUT')
r.update(status='RUNNING',device_launch=True);save()
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:r['checks']=list(pool.map(probe,range(16)))
r['status']='PASS' if all(x['status']=='PASS' for x in r['checks']) else 'FAIL';save()
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s);raise SystemExit(0 if r['status']=='PASS' else 1)
'''
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=250)
Path('context-probe.stdout.log').write_text(q.stdout);Path('context-probe.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.stdout.strip():print(q.stdout.strip())
raise SystemExit(q.returncode)
