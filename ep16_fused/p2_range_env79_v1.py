"""Read the failing Range boundary and selected OPP installation; no NPU launch."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,os,pathlib,re,shlex,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-p2-ac81daf-host79-v1')
case=root/'bs512-v2/candidate-bs512-m512-p2stagesubmit79-v2'
cfg=json.loads((root/'prepare-receipt.json').read_text())
command=json.loads((case/'command.json').read_text())
keys=['ASCEND_HOME_PATH','ASCEND_OPP_PATH','ASCEND_CUSTOM_OPP_PATH','ASCEND_AICPU_PATH','ASCEND_TOOLKIT_HOME','LD_LIBRARY_PATH','PYTHONPATH']
r={'read_only':True,'device_launch':False,'exports':{k:command['exports'][k] for k in keys if k in command['exports']}}
text=(case/'stderr.log').read_text(errors='replace')
lines=text.splitlines();windows=[]
for i,line in enumerate(lines):
 if any(token in line for token in ['-- Process','RuntimeError:','opType: Range','EZ9999','cannot be found','test_ep_low_latency.py']):
  if len(windows)>=8:break
  windows.append({'line':i+1,'text':'\n'.join(lines[max(0,i-4):min(len(lines),i+12)])[:1800]})
r['error_windows']=windows
r['stdout_tail']=(case/'stdout.log').read_text(errors='replace')[-1800:]
phases=collections.Counter()
for f in case.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
 try:phases[json.loads(f.read_text().splitlines()[-1]).get('phase','unknown')]+=1
 except (ValueError,IndexError):pass
r['phases']=dict(phases)
r['environments']=[]
for cann in ['/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/cann-9.2.T101']:
 code='import json,os;print(json.dumps({k:os.environ.get(k) for k in '+repr(keys)+'}))'
 shell='source '+shlex.quote(cann+'/set_env.sh')+' >/dev/null 2>&1\n'
 if cann==cfg['cann']:
  for k,v in command['exports'].items():
   if k in keys:shell+='export '+k+'='+shlex.quote(v)+'\n'
 q=subprocess.run(['bash','--noprofile','--norc','-c',shell+shlex.join(['python3','-c',code])],capture_output=True,text=True,timeout=20)
 row={'cann':cann,'rc':q.returncode}
 if q.returncode:row['error']=q.stderr[-300:]
 else:
  env=json.loads(q.stdout);row['env']=env
  opp=pathlib.Path(env.get('ASCEND_OPP_PATH') or cann+'/opp')
  row.update(opp=str(opp),opp_exists=opp.exists(),opp_resolved=str(opp.resolve()))
  row['range_files']=[];row['versions']=[];visited=set();deadline=time.monotonic()+25
  for directory,children,files in os.walk(opp,followlinks=True):
   if time.monotonic()>deadline:row['walk_timeout']=True;break
   actual=os.path.realpath(directory)
   if actual in visited:children[:]=[];continue
   visited.add(actual)
   children[:]=[x for x in children if x not in ['.git','__pycache__']]
   for name in files:
    path=pathlib.Path(directory)/name
    if 'range' in name.lower() and len(row['range_files'])<24:row['range_files'].append(str(path))
    if name in ['version.info','version.cfg','version.json'] and len(row['versions'])<6:
     row['versions'].append({'path':str(path),'text':path.read_text(errors='replace')[:800]})
  row['range_config_dirs']=[str(p) for p in opp.glob('built-in/op_impl/ai_core/tbe/config/*')][:30]
 r['environments'].append(row)
output=json.dumps(r,separators=(',',':'));assert len(output.encode())<28000
print(output)
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=110)
if p.returncode:raise RuntimeError('Range environment audit failed: '+p.stderr[-600:])
print(p.stdout.strip())
