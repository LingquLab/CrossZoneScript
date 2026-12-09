"""Prepare an isolated BS32/M256 EP16 LL ST runtime; do not launch kernels."""
import json,pathlib,subprocess
from transport import find_ssh
HERE=pathlib.Path(__file__).resolve().parent
REMOTE=r'''
import hashlib,json,os,pathlib,shlex,shutil,socket,subprocess,sys,zipfile
BUILD=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1')
ROOT=BUILD/'ll-st-bs32-m256-clock-v1'
REV='a2c66dcc19e94bd90cab7e58776741c2324a740d'
assert ROOT.is_dir(),'Expected initial preparation directory'
old=json.loads((ROOT/'prepare-receipt.json').read_text())
assert old['status']=='BLOCKED' and old['device_launch'] is False and old['phase']=='occupancy'
assert old['checks']==[{'name':'occupancy','exit_code':0}], 'Preparation advanced; inspect completed effects'
assert not (ROOT/'runtime').exists(), 'Do not replay a prior runtime installation'
assert not (ROOT/'prepare-receipt-attempt1.json').exists()
(ROOT/'prepare-receipt-attempt1.json').write_text(json.dumps(old,indent=2))
prior=json.loads((BUILD/'build-receipt.json').read_text());assert prior['status']=='PASS' and prior['revision']==REV
source=BUILD/'source';assert subprocess.check_output(['git','-C',source,'rev-parse','HEAD'],text=True).strip()==REV
assert not subprocess.check_output(['git','-C',source,'status','--porcelain','--untracked-files=no'],text=True).strip()

state={'status':'PREPARING','revision':REV,'root':str(ROOT),'device_launch':False,'phase':'occupancy','gid_index':3,'checks':[]}
def save():(ROOT/'prepare-receipt.json').write_text(json.dumps(state,indent=2))
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def run(name,args,timeout=120,cwd=None):
 state['phase']=name;save()
 q=subprocess.run([str(x) for x in args],text=True,capture_output=True,timeout=timeout,cwd=cwd)
 (ROOT/(name+'.stdout.log')).write_text(q.stdout);(ROOT/(name+'.stderr.log')).write_text(q.stderr)
 state['checks'].append({'name':name,'exit_code':q.returncode});save()
 if q.returncode:raise RuntimeError('Preparation command failed: '+name)
 return q.stdout.strip()
cann=pathlib.Path(prior['cann']);sdk=pathlib.Path(prior['sdk']);donor=pathlib.Path(prior['python'])
prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
settings={'ASCEND_HOME_PATH':str(cann),'SHMEM_ROOT':str(sdk),'TORCH_DEVICE_BACKEND_AUTOLOAD':'0','PIP_NO_INDEX':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
for k,v in settings.items():prefix+='export '+k+'='+shlex.quote(v)+'\n'
def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
save()
try:
 checker=ROOT/'check_npu_status.py';checker.write_text(CHECKER)
 inventory=ROOT/'env_list.json';inventory.write_text(json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'host81-ep16','ssh':'local'}]}))
 occupancy=json.loads(run('occupancy',shell([sys.executable,checker,inventory,'--wait-timeout','120','--interval','5']),timeout=150))
 environment=occupancy['environments'][0]
 assert all(d['state']=='idle' for d in environment['devices']) and len(environment['devices'])==16
 state['occupancy']={'status':environment['status'],'idle_devices':[d['id'] for d in environment['devices']]}
 gid_rows=[]
 ib=pathlib.Path('/sys/class/infiniband')
 if ib.is_dir():
  for f in sorted(ib.glob('*/ports/*/gids/3'))[:64]:
   row={'device':f.parents[3].name,'port':f.parents[1].name}
   try:
    value=f.read_text().strip();row.update(nonzero=any(c not in '0:' for c in value),ipv4_mapped='ffff:' in value.lower())
   except OSError as exc:row.update(nonzero=None,read_errno=exc.errno)
   p=f.parent.parent/'gid_attrs'/'ndevs/3'
   try:row['interface']=p.read_text().strip() if p.is_file() else None
   except OSError as exc:row['interface_read_errno']=exc.errno
   gid_rows.append(row)
 state['gid3']={'records':gid_rows,'nonzero_count':sum(r['nonzero'] is True for r in gid_rows)}
 state['gid3']['qualification']='sysfs-observation-only; index3 explicitly supplied by user; actual QP/NIC mapping not established by this probe'
 readable=[r for r in gid_rows if r.get('nonzero') is not None]
 if readable:assert any(r['nonzero'] for r in readable),'GID index3 is zero on every readable port'
 for port in [24832,24833]:
  with socket.socket() as sock:sock.bind(('127.0.0.1',port))
 state['ports']=[24832,24833]
 runtime=ROOT/'runtime'
 state['phase']='reuse-existing-runtime';save()
 # Copy only the small existing virtual prefix. Torch and torch_npu stay in
 # their existing shared site-packages through the preserved donor .pth files.
 shutil.copytree(donor.parents[1],runtime,symlinks=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
 py=runtime/'bin/python'
 site=pathlib.Path(run('runtime-site-path',[py,'-c','import sysconfig;print(sysconfig.get_path("purelib"))']))
 assert site.is_relative_to(runtime)
 wheel=pathlib.Path(prior['wheel']['file']);assert sha(wheel)==prior['wheel']['sha256']=='f78e32d074b5751bea98db90a3885e5a2be01ba140996defe71f006574adb8d4'
 package=site/'deep_ep'
 if package.is_symlink():package.unlink()
 elif package.exists():shutil.rmtree(package)
 with zipfile.ZipFile(wheel) as archive:
  for name in archive.namelist():
   rel=pathlib.PurePosixPath(name);assert not rel.is_absolute() and '..' not in rel.parts
  archive.extractall(site)
 state['runtime_reuse']={'donor':str(donor.parents[1]),'dependency_installations':0,'wheel_deployment':'private-copy/unzip; original runtime unchanged'}
 probe='import hashlib,json,sysconfig,torch,torch_npu,deep_ep;from pathlib import Path;from deep_ep._native import require_native;n=require_native("EP16 LL ST preparation");assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";assert not torch.npu.is_initialized();lib=Path(n.shmem_library_path()).resolve();print(json.dumps(dict(package=str(Path(deep_ep.__file__).resolve()),torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),sdk_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),npu_initialized=torch.npu.is_initialized())))'
 state['runtime_identity']=json.loads(run('candidate-import',shell([py,'-c',probe]),timeout=90,cwd=ROOT))
 assert state['runtime_identity']['sdk_sha256']==prior['sdk_library_sha256']
 state.update(status='PREPARED',phase='complete',python=str(py),source=str(source),wheel_sha256=prior['wheel']['sha256'],checker_sha256=sha(checker),cann=str(cann),sdk=str(sdk),st_script_sha256=sha(source/'tests/elastic/test_ep_low_latency.py'))
except Exception as exc:
 state.update(status='BLOCKED',error_type=type(exc).__name__,error=str(exc)[:450])
save()
print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if state['status']=='PREPARED' else 1)
'''
code='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+REMOTE
p=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,text=True,capture_output=True,timeout=480)
pathlib.Path('st-prepare.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('st-prepare.stderr.log').write_text(p.stderr,encoding='utf-8')
try:data=json.loads(p.stdout)
except ValueError:raise RuntimeError('Preparation output unavailable; inspect remote prepare-receipt before any retry')
if p.returncode:raise RuntimeError('ST preparation blocked; no test launched: '+json.dumps(data,separators=(',',':'))[:3200])
assert data['status']=='PREPARED' and not data['device_launch']
text=json.dumps(data,separators=(',',':'));assert len(text.encode())<14000
print(text)
