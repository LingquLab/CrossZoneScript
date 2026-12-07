import json,os,subprocess
from pathlib import Path
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote=r"""set -e
source /usr/local/Ascend/cann-9.2.0/set_env.sh
python3 - <<'PY'
import json,os,re,socket
from pathlib import Path
print(json.dumps({'host':socket.gethostname(),'scope':'read-only HCCL effective topology configuration evidence','current_shell_only':{k:os.environ.get(k) for k in ('RANK_TABLE_FILE','HCCL_RANK_TABLE_FILE','HCCL_TOPO_FILE','HCCL_TOPOLOGY_FILE','HCCL_OP_EXPANSION_MODE','ASCEND_HOME_PATH')}}))
base=Path('/home/h30059441/tilexr-pr271-81bb1db4')
for folder in ('alltoall-16p-aiv-preferred','alltoall-16p-aiv'):
 p=base/'results'/folder/'receipt.json'
 if p.is_file():
  d=json.loads(p.read_text());print(json.dumps({'receipt':str(p),'command':d.get('command'),'identity':d.get('identity')}))
pids=('2069200','4067986','1808324')
pat=re.compile(r'rank.?table|rank.?graph|topo.*(file|path|json|load|init)|(?:file|path).*topo|CalcHostDPUOnly|hostDpuOnly|HOST_NET|DEV_NET|UB_CTP|ROCE|super.?pod|serverId|logicSuperPod',re.I)
for pid in pids:
 for p in (base/'logs/plog').rglob('plog-'+pid+'_*.log'):
  out=[]
  for line in p.read_text(errors='replace').splitlines():
   if pat.search(line):
    out.append(line[:1200])
   if len(out)>=38:break
  print(json.dumps({'log':str(p),'configuration_evidence':out}))
root=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test')
p=root/'common/src/hccl_test_common.cc'
if p.is_file():
 lines=p.read_text(errors='replace').splitlines();chosen=set()
 for i,x in enumerate(lines):
  if re.search(r'HcclCommInitRootInfoConfig|HcclGetRootInfo|RANK_TABLE|rank_table|rankTable',x):chosen.update(range(max(0,i-5),min(len(lines),i+9)))
 print(json.dumps({'installed_test_source':str(p),'config_init_excerpts':[str(i+1)+': '+lines[i] for i in sorted(chosen)][:130]}))
# Discover configuration names only; do not export unrelated configuration content.
for sub in ('aarch64-linux/config','hcomm','hccl','conf','config'):
 d=Path('/usr/local/Ascend/cann-9.2.0')/sub
 if d.exists():
  files=[str(p) for p in d.rglob('*') if p.is_file() and re.search(r'topo|rank.?table|hccn',p.name,re.I)]
  print(json.dumps({'config_root':str(d),'matching_paths':files[:35]}))
PY
"""
cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-assessment','--connect-timeout','8','--timeout','80','-I','--','bash','-s']
r=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=105)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:45000],'stderr':r.stderr.decode('utf-8',errors='replace')[:500]}))
raise SystemExit(0 if r.returncode==0 else 3)
