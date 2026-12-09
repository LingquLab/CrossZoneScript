"""Locate retained HCCL validation, launch tools and RootInfo on .84 without running tests."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,os,pathlib,shutil,subprocess
found=[];binaries=[];routes=[];visited=0
skip={'.git','.cache','.local','.npm','.vscode-server','miniforge3','miniconda3','node_modules','3rdparty','third_party','site-packages','examples','src','source','include','runtime-build','runtime-install','fixtures','testcase'}
root=pathlib.Path('/root')
roots=[(str(p),3) for p in sorted(root.iterdir()) if p.is_dir() and any(s in p.name.lower() for s in ('ubx','hccl','qualif','mpi'))]
roots += [(str(p),5) for parent in ('/opt','/usr/local') for p in pathlib.Path(parent).glob('*')
 if p.is_dir() and any(s in p.name.lower() for s in ('mpi','hpcx'))]
for parent,maxdepth in roots:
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
   if ('hccl' in lower or 'qualification' in lower) and name!='CMakeLists.txt' and name.endswith(('.json','.log','.txt','.csv')) and len(found)<48:
    try:
     stat=path.stat();row={'path':str(path),'bytes':stat.st_size}
     if stat.st_size<65536:
      text=path.read_text(errors='replace')
      if name.endswith('.json'):
       try:
        value=json.loads(text)
        if isinstance(value,dict):row['keys']=list(value)[:24]
       except ValueError:row['invalid_json']=True
      row['selected_lines']=[line[:240] for line in text.splitlines()
       if any(s in line.lower() for s in ('pass','fail','correct','aiv_only','9.2.t101','25.9.0','rank_size','rank size','16','command'))][-8:]
     found.append(row)
    except OSError:pass
  if visited>80000:break
 if visited>80000:break
system=[];documentation=[]
for pattern in ('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/*','/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test/bin/*'):
 import glob
 system.extend(glob.glob(pattern))
hccl=pathlib.Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test')
for file in hccl.glob('*'):
 if file.is_file() and file.suffix.lower() in ('.md','.txt','.sh'):
  documentation.append({'path':str(file),'bytes':file.stat().st_size})
output=pathlib.Path('/root/ubx-ep16-urma-84-topology/hccl_rootinfo.json');output.parent.mkdir(exist_ok=True)
topology={'path':str(output),'exists':output.exists()}
if not output.exists():
 with (output.parent/'rootinfo-generator.log').open('wb') as log:
  result=subprocess.run(['mindcluster-tools','rootinfo','--output',str(output)],stdout=log,stderr=subprocess.STDOUT,timeout=90)
 topology['generation_exit_code']=result.returncode
if output.is_file():
 data=json.loads(output.read_text());topology['keys']=list(data)[:12];topology['bytes']=output.stat().st_size
print(json.dumps({'visited_files':visited,'search_truncated':visited>80000,'validation_candidates':found,
 'binaries':binaries,'system_hccl_binaries':system[:20],'rootinfo_candidates':routes,
 'hccl_documentation':documentation,'hccl_directory_entries':[p.name for p in hccl.glob('*')][:20],
 'topology':topology,
 'tools':{n:shutil.which(n) for n in ('mindcluster-tools','hccn_tool','hccl_test','mpirun','mpiexec')}}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.84',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=150)
 Path('urma-ep16-84-prerequisites.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))

if __name__=='__main__':main()
