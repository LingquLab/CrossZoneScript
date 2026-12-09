"""Read narrow .84 validation/tool evidence and prepare its CLOS RootInfo; bound output."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,os,pathlib,re,subprocess
root=pathlib.Path('/root');candidates=[]
selected=sorted([p for p in root.iterdir() if p.is_dir() and any(s in p.name.lower() for s in ('qualif','hccl','replacement'))],key=lambda p:(0 if 'qualif' in p.name.lower() else 1 if 'replacement' in p.name.lower() else 2,str(p)))
for parent in selected:
 for directory,children,files in os.walk(parent):
  depth=len(pathlib.Path(directory).relative_to(parent).parts)
  children[:]=[n for n in children if n not in ('src','source','include','examples','.git','CMakeFiles','3rdparty')] if depth<3 else []
  for name in files:
   if name=='CMakeCache.txt' or not name.endswith(('.log','.json')):continue
   file=pathlib.Path(directory)/name
   if not any(s in str(file).lower() for s in ('hccl','qualif')):continue
   if len(candidates)>=32:break
   candidates.append({'path':str(file),'bytes':file.stat().st_size})
  if len(candidates)>=32:break
 if len(candidates)>=32:break
mpi=[]
for pattern in ('/root/*mpi*/bin/mpirun','/root/*mpi*/bin/mpiexec','/opt/*/ompi/bin/mpirun',
 '/opt/*/bin/mpirun','/usr/local/*mpi*/bin/mpirun','/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/*/bin/mpirun'):
 import glob
 mpi.extend(glob.glob(pattern))
hccl=pathlib.Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test')
readme=(hccl/'README.md').read_text(errors='replace')
lines=[s[:180] for s in readme.splitlines() if re.search(r'mpirun|mpiexec|reduce_test|aiv_only|--help',s,re.I)]
deps=subprocess.run(['ldd',str(hccl/'bin/reduce_test')],capture_output=True,text=True,timeout=15)
missing=[s.strip()[:180] for s in deps.stdout.splitlines() if 'not found' in s or 'mpi' in s.lower()]
topology=pathlib.Path('/root/ubx-ep16-urma-84-topology');data=json.loads((topology/'hccl_rootinfo.json').read_text())
def objects(node,key):
 if isinstance(node,dict):
  if key in node:yield node
  for child in node.values():yield from objects(child,key)
 elif isinstance(node,list):
  for child in node:yield from objects(child,key)
def clean(node):
 if isinstance(node,list):
  node[:]=[v for v in node if not(isinstance(v,dict) and isinstance(v.get('addr'),str) and len(v['addr'])==12)]
  for child in node:clean(child)
 elif isinstance(node,dict):
  for child in node.values():clean(child)
clean(data);devices=list(objects(data,'device_id'));assert len(devices)==16
for device in devices:
 entries=list(objects(device,'addr'));assert entries and all(re.fullmatch('[a-fA-F0-9]{32}',e['addr']) for e in entries)
 aggregate=[e for e in entries if len(e['ports'])==4];assert len(aggregate)==1
 ports=set(aggregate[0]['ports'])
 for entry in entries:
  if len(entry['ports'])==1 and entry['ports'][0] in ports:entry['ports']=[]
 owned=[p for e in entries for p in e['ports']];assert len(owned)==len(set(owned))
target=topology/'same_zone_across_4p-rootinfo.json'
if target.exists():assert json.loads(target.read_text())==data
else:target.write_text(json.dumps(data))
detail={'selected_roots':[str(p) for p in sorted(selected)],'candidates':candidates,'mpi':mpi,'usage':lines,
 'missing_libraries':missing,'topology':str(target)}
(topology/'prerequisite-detail.json').write_text(json.dumps(detail))
# Return at most a few paths and usage lines; complete discovery remains on the target.
output={'record_paths':[r['path'][:140] for r in candidates if 'record' in r['path'].lower() or 'qualif' in r['path'].lower()][:3],
 'candidate_count':len(candidates),'selected_roots':[p.name[:80] for p in sorted(selected)][:5],
 'mpi':mpi[:2],'usage':lines[:4],'missing_libraries':missing[:3],'rootinfo':str(target),'devices':len(devices)}
text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2200
print(text)
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.84',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=70)
 Path('urma-ep16-84-prerequisite-detail.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))

if __name__=='__main__':main()
