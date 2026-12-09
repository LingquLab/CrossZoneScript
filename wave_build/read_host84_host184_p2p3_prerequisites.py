"""Read-only prerequisites for BS256 P2/P3 on the two authorized new hosts."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,platform,subprocess
from pathlib import Path
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
s=json.loads(q.stdout)['environments'][0]
r=dict(host=HOST,read_only=True,device_launch=False,architecture=platform.machine(),occupancy=dict(status=s['status'],busy_or_unknown=[x['id'] for x in s['devices'] if x['state']!='idle']))
r['cann']=[str(p.resolve()) for p in [Path('/usr/local/Ascend/cann-9.3.0'),Path('/usr/local/Ascend/cann-9.2.T101'),Path('/usr/local/Ascend/ascend-toolkit/latest')] if (p/'set_env.sh').is_file()]
paths=[Path('/root/miniforge3/envs/py311_luya/bin/python'),Path('/root/miniforge3/bin/python'),Path('/usr/bin/python3')]
r['python']=[]
for p in paths:
 if not p.is_file():continue
 code='import importlib.util,json,sys;print(json.dumps(dict(version=sys.version.split()[0],modules={m:importlib.util.find_spec(m) is not None for m in ["torch","torch_npu","pybind11","pytest"]})))'
 q=subprocess.run([str(p),'-c',code],capture_output=True,text=True,timeout=20)
 if q.returncode==0:r['python'].append(dict(path=str(p),**json.loads(q.stdout)))
r['sdk_candidates']=[]
parent=Path('/root/deepep-build-validation')
configs=list(parent.glob('*/config.json'))[:80]
seen=set()
for f in configs:
 try:cfg=json.loads(f.read_text())
 except (OSError,ValueError):continue
 sdk=Path(cfg.get('sdk','/nonexistent'));lib=sdk/'lib/libshmem.so'
 if str(sdk) in seen or not lib.is_file():continue
 seen.add(str(sdk));digest=hashlib.sha256(lib.read_bytes()).hexdigest()
 if digest=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8':
  r['sdk_candidates'].append(dict(path=str(sdk),sha256=digest,config=str(f)))
  if len(r['sdk_candidates'])==2:break
r['private_root_parent_exists']=parent.is_dir()
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=1800
print(text)
'''
def read(host):
 try:
  command=find_ssh(host)
  q=subprocess.run([*command,'python3 -'],input='HOST='+repr(host)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=120)
  Path('p2p3-prereq-'+host+'.stdout.log').write_text(q.stdout);Path('p2p3-prereq-'+host+'.stderr.log').write_text(q.stderr)
  if q.returncode:return dict(host=host,status='READ_SAVED_PROBE_LOG',device_launch=False)
  return json.loads(q.stdout)
 except (RuntimeError,subprocess.TimeoutExpired) as exc:return dict(host=host,status='PROBE_UNAVAILABLE',error_type=type(exc).__name__,device_launch=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.84','90.90.93.184']))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'));assert len(text.encode())<=4096
print(text)
assert any('occupancy' in r for r in rows),'Neither authorized host could be inspected'
