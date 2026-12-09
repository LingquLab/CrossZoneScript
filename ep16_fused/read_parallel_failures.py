"""Read terminal ST failures and locate existing pytest dependencies, without reruns."""
import concurrent.futures,json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess
build=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host'+SUFFIX+'-v1');root=build/'ll-st-bs32-m256-clock-v1'
r={'host':'90.90.93.'+SUFFIX,'read_only':True,'journals':[],'stderr_tail':None,'pytest_candidates':[]}
for name,p in [('build',build/'build-receipt.json'),('test',root/'test-receipt.json')]:
 d=json.loads(p.read_text());row={'journal':name,**{k:d[k] for k in ['status','phase','revision','error','exit_code','device_launch','posttest_idle_devices','wheel','python','compiler_version'] if k in d}}
 if name=='build':row['checks']=d['checks']
 r['journals'].append(row)
assert r['journals'][1]['status'] in ['FAIL','TIMED_OUT']
r['stderr_tail']=(root/'test.stderr.log').read_text(errors='replace')[-14000:]
probe='import importlib.util,json,sys;mods={};\nfor m in ["pytest","_pytest","pluggy","iniconfig","packaging","pygments"]:\n try:s=importlib.util.find_spec(m);mods[m]=str(s.origin) if s else None\n except (ImportError,ValueError):mods[m]=None\nprint(json.dumps({"version":sys.version.split()[0],"modules":mods}))'
paths=[root/'runtime/bin/python',pathlib.Path('/root/miniforge3/bin/python'),pathlib.Path('/usr/bin/python3'),pathlib.Path('/root/miniforge3/envs/py311_luya/bin/python')]
for p in paths:
 if not p.is_file():continue
 q=subprocess.run([str(p),'-c',probe],text=True,capture_output=True,timeout=20)
 r['pytest_candidates'].append({'python':str(p),**json.loads(q.stdout)} if q.returncode==0 else {'python':str(p),'exit_code':q.returncode})
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<22000;print(text)
'''
def read(host):
 p=subprocess.run([*find_ssh(host),'python3 -'],input='SUFFIX='+repr(host.rsplit('.',1)[1])+'\n'+REMOTE,text=True,capture_output=True,timeout=140)
 pathlib.Path('read-failure-'+host+'.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('read-failure-'+host+'.stderr.log').write_text(p.stderr,encoding='utf-8')
 assert p.returncode==0,'Terminal failure inspection failed on '+host
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.84','90.90.93.184']))
text=json.dumps({'hosts':rows},separators=(',',':'));assert len(text.encode())<46000;print(text)
