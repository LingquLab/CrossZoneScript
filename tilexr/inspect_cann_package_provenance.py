import json,os,subprocess
from pathlib import Path
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote=r"""set -e
source /usr/local/Ascend/cann-9.2.0/set_env.sh
python3 - <<'PY'
import hashlib,json,os,re,socket,subprocess
from pathlib import Path
root=Path('/usr/local/Ascend/cann-9.2.0')
print(json.dumps({'host':socket.gethostname(),'selected_env':{k:os.environ.get(k) for k in ('ASCEND_HOME_PATH','ASCEND_OPP_PATH','LD_LIBRARY_PATH','ASCEND_CUSTOM_OPP_PATH','ASCEND_AICPU_PATH','HCCL_OP_EXPANSION_MODE')},'ascend_entries':[{'path':str(p),'resolved':str(p.resolve())} for p in Path('/usr/local/Ascend').iterdir()][:25]}))
meta=[]
for pattern in ('*version*','*/*version*','*/*/*version*','*/*/*install*.info','*/*/ascend_*_install.info'):
 for p in root.glob(pattern):
  if p.is_file() and p.stat().st_size<16000 and p not in meta:meta.append(p)
for p in meta[:25]:
 print(json.dumps({'metadata':str(p),'content':p.read_text(errors='replace')[:2400]}))
for p in (Path('/etc/Ascend/ascend_cann_install.info'),Path('/etc/ascend_install.info')):
 if p.is_file():print(json.dumps({'installation_record':str(p),'content':p.read_text(errors='replace')[:2500]}))
binary=root/'tools/hccl_test/bin/alltoall_test'
for argv in (['ldd',str(binary)],['readelf','-d',str(binary)]):
 r=subprocess.run(argv,capture_output=True,text=True,timeout=15)
 lines=[x for x in r.stdout.splitlines() if re.search(r'hccl|hcomm|ascend|RPATH|RUNPATH',x,re.I)]
 print(json.dumps({'command':argv,'exit_code':r.returncode,'selected_output':lines[:35]}))
libs=[]
for sub in ('aarch64-linux/lib64','hcomm','hccl','compat'):
 d=root/sub
 if not d.exists():continue
 for p in d.rglob('*.so*'):
  if re.search(r'hccl|hcomm',p.name) and p.is_file() and p.resolve() not in libs:
   libs.append(p.resolve())
  if len(libs)>=20:break
for p in libs[:20]:
 print(json.dumps({'library':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'size':p.stat().st_size}))
base=Path('/home/h30059441/tilexr-pr271-81bb1db4/logs/plog')
pids=('2069200','4067986','1808324')
for pid in pids:
 for p in base.rglob('plog-'+pid+'_*.log'):
  lines=[x[:1000] for x in p.read_text(errors='replace').splitlines() if re.search(r'compat|checkcode|[Vv]ersion|libhccl|libhcomm|plugin.*(load|path)',x)]
  print(json.dumps({'runtime_log':str(p),'package_load_evidence':lines[:24]}))
PY
"""
cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-assessment','--connect-timeout','8','--timeout','100','-I','--','bash','-s']
r=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=125)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:47000],'stderr':r.stderr.decode('utf-8',errors='replace')[:500]}))
raise SystemExit(0 if r.returncode==0 else 3)
