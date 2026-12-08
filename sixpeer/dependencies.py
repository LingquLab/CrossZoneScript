import json,subprocess
from transport import find_ssh
script = r'''
import os,json,pathlib,subprocess
r={'files':[], 'versions':[]}
roots=['/root/tilexr-build-validation','/root/ubx','/root/ubx-urma-bandwidth-397a33d9c9fe','/root/ubx-urma-bandwidth-2f4b8870dc20']
for root in roots:
 if not os.path.isdir(root): continue
 count=0
 for base,dirs,files in os.walk(root):
  dirs[:]=[d for d in dirs if d not in ('.git','__pycache__','node_modules') and base.count('/')-root.count('/')<6]
  for name in files:
   if name in ('CMakeCache.txt','libtile-comm.so','libtilexr-diagnostics.so','ubx_clock_calibrate','ubx_clock_wait.o','hccl_rootinfo.json','RootInfo.json','version.info'):
    path=os.path.join(base,name); r['files'].append(path); count+=1
    if name=='CMakeCache.txt':
     rows=[line.strip() for line in pathlib.Path(path).read_text(errors='replace').splitlines() if line.startswith(('TILEXR_INSTALL:','TILEXR_URMA_INSTALL:','UBX_CLOCK_TILEXR','CMAKE_CXX_COMPILER:','ASCEND_CANN_PACKAGE_PATH:'))]
     r.setdefault('builds',[]).append({'cache':path,'settings':rows})
  if count>=70: break
for p in pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest').glob('*/version.info'):
 r['versions'].append({'path':str(p),'fields':[x for x in p.read_text(errors='replace').splitlines() if x.startswith(('Version=','version=','timestamp='))][:4]})
print(json.dumps(r))
'''
results=[]
for host in ['90.90.93.79','90.90.93.188']:
 p=subprocess.run([*find_ssh(host),'python3 -'],input=script,text=True,capture_output=True,timeout=100)
 assert p.returncode==0,'Dependency inventory failed'
 results.append({'host':host,**json.loads(p.stdout)})
print(json.dumps(results))
