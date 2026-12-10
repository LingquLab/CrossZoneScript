"""Read installed CANN runtime declarations and the failed host argv; no build or launch."""
import subprocess
from transport import find_ssh
remote=r'''
import json,os,pathlib,re,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg=json.loads((root/'prepare-receipt.json').read_text())
cann=pathlib.Path(cfg['cann'])
r={'read_only':True,'device_launch':False,'cann':str(cann),'cann_resolved':str(cann.resolve())}
argv=root/'p1-queue-probe-v2/build/host-argv.json'
r['host_argv']=json.loads(argv.read_text())
headers=[]; visited=set(); deadline=time.monotonic()+45
for directory,children,files in os.walk(cann,followlinks=True):
 if time.monotonic()>deadline:raise RuntimeError('Header walk exceeded 45 seconds')
 actual=os.path.realpath(directory)
 if actual in visited:children[:]=[];continue
 visited.add(actual)
 children[:]=[x for x in children if x not in ['.git','lib64','lib32','lib','bin']]
 for name in files:
  path=str(pathlib.Path(directory)/name)
  if name.endswith(('.h','.hpp')) and ('/include/' in path or '/inc/' in path):headers.append(path)
r['headers_found']=len(headers)
r['rt_headers']=[x for x in headers if pathlib.Path(x).name in ['rt.h','rt_kernel.h','kernel.h','rt_model.h']][:40]
selected=[]
for path in headers:
 if '/acl/' not in path and 'runtime' not in path:continue
 try:
  lines=pathlib.Path(path).read_text(errors='replace').splitlines()
 except OSError:continue
 hits=[]
 for i,line in enumerate(lines):
  if re.search(r'\b(aclrtBinaryLoadFromFile|aclrtBinaryLoadFromData|aclrtBinaryGetFunction|aclrtBinaryUnLoad|aclrtLaunchKernel|aclrtLaunchKernelWithConfig|aclrtArgsHandle|aclrtLaunchKernelCfg|aclrtFuncHandle|aclrtBinHandle|ACL_RT_LAUNCH_KERNEL_ATTR_SCHEM_MODE|aclrtKernelArgsInit|aclrtKernelArgsAppend|aclrtKernelArgsFinalize)\b',line):
   hits.append({'line':i+1,'text':'\n'.join(lines[max(0,i-1):min(len(lines),i+9)])[:1200]})
 if hits:selected.append({'file':path,'declarations':hits[:30]})
r['declarations']=selected[:15]
while len(json.dumps(r).encode())>24000 and r['declarations']:
 r['declarations'].pop()
 r['truncated']=True
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=90)
if p.returncode:raise RuntimeError('Header audit failed: '+p.stderr[-400:])
print(p.stdout.strip())
