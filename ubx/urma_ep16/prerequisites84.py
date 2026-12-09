"""Locate retained HCCL validation, launch tools and RootInfo on .84 without running tests."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,os,pathlib,shutil
found=[];binaries=[];routes=[];visited=0
skip={'.git','.cache','.local','.npm','.vscode-server','miniforge3','miniconda3','node_modules','3rdparty','site-packages'}
for parent,maxdepth in (('/root',4),('/opt',5),('/usr/local/mpi',4),('/usr/local/mpich',4),('/usr/local/hpcx',5)):
 for directory,children,files in os.walk(parent):
  depth=len(pathlib.Path(directory).relative_to(parent).parts)
  children[:]=[n for n in children if n not in skip] if depth<maxdepth else []
  for name in files:
   visited+=1
   if visited>80000:break
   path=pathlib.Path(directory)/name;lower=str(path).lower()
   if name in ('mpirun','mpiexec','all_reduce_test','alltoall_test') and len(binaries)<32:
    binaries.append(str(path))
   if 'rootinfo' in name.lower() and name.endswith('.json') and len(routes)<32:routes.append(str(path))
   if ('hccl' in lower or 'qualification' in lower) and name.endswith(('.json','.log','.txt','.csv')) and len(found)<48:
    try:
     stat=path.stat();row={'path':str(path),'bytes':stat.st_size}
     if name=='record.json' and stat.st_size<65536:
      try:row['record']=json.loads(path.read_text())
      except ValueError:row['invalid_json']=True
     found.append(row)
    except OSError:pass
  if visited>80000:break
 if visited>80000:break
system=[]
for pattern in ('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/*','/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test/bin/*'):
 import glob
 system.extend(glob.glob(pattern))
print(json.dumps({'visited_files':visited,'search_truncated':visited>80000,'validation_candidates':found,
 'binaries':binaries,'system_hccl_binaries':system[:20],'rootinfo_candidates':routes,
 'tools':{n:shutil.which(n) for n in ('mindcluster-tools','hccn_tool','hccl_test','mpirun','mpiexec')}}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.84',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=80)
 Path('urma-ep16-84-prerequisites.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))

if __name__=='__main__':main()
