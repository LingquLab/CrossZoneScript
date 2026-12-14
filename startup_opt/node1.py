"""Diagnose node 1's startup deployment without allocating an NPU."""
import argparse,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
CPU=r'''
import hashlib,json,os,pathlib,re,subprocess,sys
root=pathlib.Path('/dev/shm/small-bs-opt-e5b6781b-node1')
packages=[('startup','0fd0efd747076001daa28d2f18e06c4a1af2224c','d17de7add110126b5d79175d1d3dc0b40f0a719e02dd2b742a6a73ced91f8e46'),('pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','6c29d64873da6a125a52ff070712b00a106d16fcd9b7193b2cb68d21cf81e8a1')]
rows=[]
for label,sha,want in packages:
 p=root/(label+'-'+sha[:7]);r={'label':label,'root':str(p),'exists':p.is_dir()}
 rev=p/'revision.txt';r['revision_matches']=rev.is_file() and rev.read_text().strip()==sha
 libs=list((p/'src/deep_gemm').glob('_C*.so'));r['extension_count']=len(libs)
 if len(libs)==1:r['extension_hash_matches']=hashlib.sha256(libs[0].read_bytes()).hexdigest()==want
 if (p/'src').is_dir():
  code='import pathlib,deep_gemm,json; print(json.dumps(dict(package=deep_gemm.__file__,extension=deep_gemm._C.__file__)))'
  q=subprocess.run([sys.executable,'-B','-c',code],cwd=p/'src',capture_output=True,text=True,timeout=40)
  r['import_rc']=q.returncode
  if q.returncode==0:
   try:r['import_paths']=json.loads(q.stdout.strip().splitlines()[-1])
   except ValueError:r['import_output_json']=False
  else:r['errors']=[line[:450] for line in q.stderr.splitlines() if re.match(r'^(?:ImportError|ModuleNotFoundError|OSError|RuntimeError|PermissionError):',line)][-3:]
 rows.append(r)
disks=[]
for name in ['/dev/shm','/workspace','/tmp']:
 v=os.statvfs(name);disks.append({'path':name,'free_bytes':v.f_bavail*v.f_frsize,'noexec':bool(v.f_flag & os.ST_NOEXEC)})
print(json.dumps({'node':1,'python':sys.executable,'packages':rows,'disks':disks,'worker_exists':(root/'worker_startup.py').is_file()}))
'''
JUMP=r'''
import json,shlex,subprocess
shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1;export PYTHONDONTWRITEBYTECODE=1;python3 -'
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58',shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])],input=CPU,text=True,capture_output=True,timeout=110)
if p.returncode==0:print(p.stdout.strip())
else:print(json.dumps({'node':1,'remote_rc':p.returncode,'stderr_present':bool(p.stderr)}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 with tempfile.TemporaryFile() as f:
  f.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());f.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=f,timeout=125))
 (Path.cwd()/'startup-opt-node1-diagnostic.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
