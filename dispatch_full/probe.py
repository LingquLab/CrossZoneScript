import json
from pathlib import Path
from auth import run_jump

remote = r'''
import concurrent.futures,json,shlex,subprocess
code = r"""
import glob,importlib.metadata,json,os,shutil,subprocess
def version(name):
 try:return importlib.metadata.version(name)
 except importlib.metadata.PackageNotFoundError:return None
dirs=sorted(glob.glob('/workspace/*')+glob.glob('/dev/shm/*tile*'))[:40]
try:
 p=subprocess.run(['find','/workspace','/dev/shm','/opt','-maxdepth','6','-name','libtile-comm.so'],capture_output=True,text=True,timeout=15)
 libraries=p.stdout.splitlines()[:25]
except subprocess.TimeoutExpired:libraries=['SEARCH_TIMED_OUT']
r=dict(python=__import__('sys').executable,torch=version('torch'),torch_npu=version('torch-npu'),numpy=version('numpy'),tilelang=version('tilelang'),libraries=libraries,workspace_entries=dirs,shm_free=shutil.disk_usage('/dev/shm').free,git=shutil.which('git'),cmake=shutil.which('cmake'),elfutils_headers=os.path.isfile('/usr/include/elfutils/libdwfl.h'))
print(json.dumps(r))
"""
def node(suffix):
 host='7.248.102.'+str(suffix)
 node_code='\n'.join([
  'import json,subprocess', 'code='+repr(code), 'rows=[]',
  "for container in ('megamoe_hzy_p257','deepep_test'):",
  ' try:',
  "  p=subprocess.run(['docker','exec',container,'/usr/local/python3.12.13/bin/python3','-c',code],capture_output=True,text=True,timeout=25)",
  "  rows.append(dict(container=container,exit=p.returncode,facts=json.loads(p.stdout) if p.returncode==0 else None,error=p.stderr[-500:] if p.returncode else ''))",
  " except subprocess.TimeoutExpired:rows.append(dict(container=container,status='TIMED_OUT'))",
  'print(json.dumps(rows))'])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+host,'python3 -c '+shlex.quote(node_code)],capture_output=True,text=True,timeout=65)
 assert p.returncode==0,'CPU environment read failed on '+host+': '+p.stderr[-300:]
 return dict(host=host,containers=json.loads(p.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(node,[61,62]))
print(json.dumps(dict(read_only=True,npu_started=False,hosts=rows)))
'''
compile(remote, 'dispatch-full-cpu-environment', 'exec')
data=json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=90))
Path('dispatch-full-cpu-environment.json').write_text(json.dumps(data, indent=2))
print(json.dumps(data, ensure_ascii=True))
