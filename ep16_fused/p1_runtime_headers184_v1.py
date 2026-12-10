"""Read installed CANN runtime declarations and the failed host argv; no build or launch."""
import subprocess
from transport import find_ssh
remote=r'''
import json,pathlib,re,shutil,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg=json.loads((root/'prepare-receipt.json').read_text())
cann=pathlib.Path(cfg['cann'])
r={'read_only':True,'device_launch':False,'cann':str(cann),'cann_resolved':str(cann.resolve())}
argv=root/'p1-queue-probe-v2/build/host-argv.json'
r['host_argv']=json.loads(argv.read_text())
rg=shutil.which('rg')
if not rg:raise RuntimeError('rg unavailable for bounded header lookup')
p=subprocess.run([rg,'--files','--follow',str(cann)],capture_output=True,text=True,timeout=45)
headers=[x for x in p.stdout.splitlines() if x.endswith(('.h','.hpp')) and ('/include/' in x or '/inc/' in x)]
r['file_scan_rc']=p.returncode
r['rt_headers']=[x for x in headers if pathlib.Path(x).name in ['rt.h','rt_kernel.h','kernel.h','rt_model.h']][:40]
selected=[]
for path in headers:
 if 'runtime' not in path:continue
 try:
  lines=pathlib.Path(path).read_text(errors='replace').splitlines()
 except OSError:continue
 hits=[]
 for i,line in enumerate(lines):
  if re.search(r'\b(rtDevBinaryRegister|rtDevBinaryUnRegister|rtFunctionRegister|rtKernelLaunchWithFlagV2|rtArgsEx_t|rtTaskCfgInfo_t|rtDevBinary_t)\b',line):
   hits.append({'line':i+1,'text':'\n'.join(lines[max(0,i-1):min(len(lines),i+4)])[:900]})
 if hits:selected.append({'file':path,'declarations':hits[:12]})
r['declarations']=selected[:15]
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=90)
if p.returncode:raise RuntimeError('Header audit failed: '+p.stderr[-400:])
print(p.stdout.strip())
