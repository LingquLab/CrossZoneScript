"""Inspect only node 1's current-task deployment, imports, and available execution filesystems."""
import argparse,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
CPU=r'''
import hashlib,json,os,pathlib,subprocess,sys
root=pathlib.Path('/workspace/small-bs-opt-e5b6781b-node1')
rows=[]
for label,short in [('main','d488218'),('pull4','cb8f76b'),('candidate','39dac28')]:
 p=root/(label+'-'+short)
 code='import deep_gemm,pathlib,hashlib,json;p=pathlib.Path(deep_gemm._C.__file__);print(json.dumps(dict(file=deep_gemm.__file__,sha256=hashlib.sha256(p.read_bytes()).hexdigest())))'
 q=subprocess.run([sys.executable,'-B','-c',code],cwd=p/'src',capture_output=True,text=True,timeout=30)
 row={'label':label,'import_rc':q.returncode}
 if q.returncode==0:
  try:row['import']=json.loads(q.stdout.strip().splitlines()[-1])
  except ValueError:row['parse_failed']=True
 else:row['error_types']=[x.split(':',1)[0] for x in q.stderr.splitlines() if x.startswith(('ImportError:','ModuleNotFoundError:','OSError:','RuntimeError:'))]
 usage=subprocess.run(['du','-sk',str(p)],capture_output=True,text=True,timeout=15)
 row['deployment_KiB']=int(usage.stdout.split()[0]) if usage.returncode==0 else None
 rows.append(row)
disks=[]
for path in ['/workspace','/tmp','/dev/shm']:
 s=os.statvfs(path);disks.append({'path':path,'free_bytes':s.f_bavail*s.f_frsize,'noexec':bool(s.f_flag & os.ST_NOEXEC)})
print(json.dumps({'node':1,'imports':rows,'disks':disks}))
'''
JUMP=r'''
import json,subprocess
command='docker exec -i deepep_test bash -lc '+__import__('shlex').quote('source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1;export PYTHONDONTWRITEBYTECODE=1;python3 -')
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58',command],input=CPU,text=True,capture_output=True,timeout=150)
if p.returncode==0:print(p.stdout.strip())
else:print(json.dumps({'node':1,'rc':p.returncode,'stderr_present':bool(p.stderr)}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 with tempfile.TemporaryFile() as f:
  f.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());f.seek(0)
  report=json.loads(run_jump(args,'python3 -',input_file=f,timeout=165))
 print(json.dumps(report,separators=(',',':')))
if __name__=='__main__':main()
