"""Inspect both additional authorized hosts concurrently, without kernel launches."""
import concurrent.futures,json,pathlib,subprocess
from transport import find_ssh
HERE=pathlib.Path(__file__).resolve().parent
REMOTE=r'''
import hashlib,json,pathlib,shlex,subprocess,sys
base=pathlib.Path('/root/deepep-build-validation');suffix=HOST.rsplit('.',1)[1]
r={'host':HOST,'device_launch':False,'configs':[],'environments':[]}
configs=[];pys=[]
for root in sorted(base.glob('*host'+suffix+'*'))[:50]:
 for f in sorted(list(root.glob('config.json'))+list(root.glob('*/config.json')))[:8]:
  try:d=json.loads(f.read_text())
  except (OSError,ValueError):continue
  row={'config':str(f),**{k:d[k] for k in ['sdk','cann','python'] if k in d and isinstance(d[k],str)}}
  receipt=f.with_name('prepare-receipt.json')
  if receipt.is_file():
   try:
    p=json.loads(receipt.read_text());row['status']=p.get('status')
    for label,v in p.get('runtimes',{}).items():
     if isinstance(v,dict) and isinstance(v.get('python'),str):pys.append(v['python']);row.setdefault('runtimes',{})[label]=v['python']
   except (OSError,ValueError):pass
  if isinstance(d.get('python'),str):pys.append(d['python'])
  configs.append(row)
r['configs']=configs[:8]
selected=next((d for d in configs if d.get('cann') and pathlib.Path(d['cann'],'set_env.sh').is_file()),None)
cann=selected['cann'] if selected else '/usr/local/Ascend/cann-9.3.0'
prefix='set -e\nsource '+shlex.quote(cann+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
probe='import importlib.util,json,sys;mods={m:importlib.util.find_spec(m) is not None for m in ["torch","torch_npu","pybind11","wheel","setuptools"]};r={"python":sys.executable,"version":sys.version.split()[0],"modules":mods};import torch,torch_npu;r.update(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),npu_initialized=torch.npu.is_initialized());assert not r["npu_initialized"];print(json.dumps(r))'
pys+=['/home/miniforge3/envs/tyf_py311/bin/python','/root/miniforge3/envs/py311_luya/bin/python','/root/miniforge3/bin/python']
for py in list(dict.fromkeys(pys))[:6]:
 if not pathlib.Path(py).is_file():continue
 q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([py,'-c',probe])],text=True,capture_output=True,timeout=35)
 if q.returncode==0:r['environments'].append(json.loads(q.stdout))
 else:r['environments'].append({'python':py,'probe_exit_code':q.returncode})
inv={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'host'+suffix,'ssh':'local'}]}
q=subprocess.run([sys.executable,'-c',CHECKER,'-','--wait-timeout','120','--interval','5'],input=json.dumps(inv),capture_output=True,text=True,timeout=155)
r['occupancy_exit_code']=q.returncode
if q.stdout:
 d=json.loads(q.stdout)['environments'][0];r['occupancy']={'status':d['status'],'devices':[{'id':x['id'],'state':x['state']} for x in d['devices']]}
for cfg in r['configs']:
 sdk=pathlib.Path(cfg.get('sdk','/nonexistent'));manifest=sdk/'deepep-sdk.json'
 if manifest.is_file():
  info=json.loads(manifest.read_text());cfg['sdk_revision']=info.get('revision');cfg['sdk_build']=info.get('build');lib=sdk/'lib/libshmem.so';cfg['sdk_lib_sha256']=hashlib.sha256(lib.read_bytes()).hexdigest() if lib.is_file() else None
print(json.dumps(r,separators=(',',':')))
'''
checker=(HERE/'check_npu_status.py').read_text()
def inspect(host):
 code='HOST='+repr(host)+'\nCHECKER='+repr(checker)+'\n'+REMOTE
 p=subprocess.run([*find_ssh(host),'python3 -'],input=code,text=True,capture_output=True,timeout=430)
 pathlib.Path('host-'+host+'.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('host-'+host+'.stderr.log').write_text(p.stderr,encoding='utf-8')
 if p.returncode:return {'host':host,'status':'PROBE_FAILED','exit_code':p.returncode}
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,['90.90.93.84','90.90.93.184']))
text=json.dumps({'read_only':True,'hosts':rows},separators=(',',':'));assert len(text.encode())<24000
print(text)
assert all('occupancy' in r for r in rows),'Inspect saved read-only probe logs for unreachable host'
