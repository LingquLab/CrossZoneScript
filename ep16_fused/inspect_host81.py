"""Read existing build configuration on the authorized host, without NPU work."""
import json, pathlib, subprocess
from transport import find_ssh
REMOTE = r'''
import importlib.util,json,pathlib,subprocess
base=pathlib.Path('/root/deepep-build-validation')
r={'host':'90.90.93.81','build_configs':[],'python_candidates':[],'toolkits':[]}
pythons={'/root/miniforge3/envs/py311_luya/bin/python','/root/miniforge3/bin/python','/usr/bin/python3'}
for top in ['ep16-wave-p3-clockv2-build-b9eaad1-host81-v1']:
 root=base/top
 for f in sorted(list(root.glob('config.json'))+list(root.glob('*/config.json')))[:8]:
  d=json.loads(f.read_text());r['build_configs'].append({'file':str(f),'paths':{k:d[k] for k in ['cann','sdk','python','source','root','venv','shmem_root'] if k in d and isinstance(d[k],str)}})
 for f in sorted(list(root.glob('prepare-receipt.json'))+list(root.glob('*/prepare-receipt.json')))[:8]:
  d=json.loads(f.read_text());row={'file':str(f),'status':d.get('status'),'runtime_pythons':[]}
  for v in d.get('runtimes',{}).values():
   if isinstance(v,dict) and isinstance(v.get('python'),str):pythons.add(v['python']);row['runtime_pythons'].append(v['python'])
  r['build_configs'].append(row)
for path in sorted(pythons):
 if not pathlib.Path(path).is_file():continue
 code='import importlib.util,json,sys;print(json.dumps({"version":sys.version.split()[0],"modules":{m:importlib.util.find_spec(m) is not None for m in ["torch","torch_npu","pybind11","wheel","setuptools"]}}))'
 p=subprocess.run([path,'-c',code],text=True,capture_output=True,timeout=20)
 if p.returncode==0:r['python_candidates'].append({'path':path,**json.loads(p.stdout)})
for root in ['/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/ascend-toolkit/latest','/usr/local/Ascend/cann']:
 p=pathlib.Path(root)
 if not p.is_dir():continue
 row={'root':root,'resolved':str(p.resolve()),'set_env':(p/'set_env.sh').is_file(),'metadata':{}}
 for rel in ['version.cfg','version.info']:
  f=p/rel
  if f.is_file():row['metadata'][rel]=f.read_text(errors='replace')[:800]
 r['toolkits'].append(row)
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=150)
pathlib.Path('host81-build-config.stdout.log').write_text(p.stdout,encoding='utf-8')
pathlib.Path('host81-build-config.stderr.log').write_text(p.stderr,encoding='utf-8')
if p.returncode:raise RuntimeError('Read-only build-config probe failed; see saved logs, exit='+str(p.returncode))
data=json.loads(p.stdout)
text=json.dumps(data,separators=(',',':'));assert len(text.encode())<14000
print(text)
