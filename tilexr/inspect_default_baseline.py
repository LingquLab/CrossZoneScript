import json, os, subprocess
from pathlib import Path

worktree = Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote = r'''set -e
python3 - <<'PY'
import json,re,socket
from pathlib import Path
base=Path('/home/h30059441/tilexr-pr271-81bb1db4')
print(json.dumps({'host':socket.gethostname(),'scope':'read-only default baseline algorithm and timing evidence'}))
logs=sorted((base/'logs/plog').rglob('*.log'),key=lambda p:p.stat().st_mtime,reverse=True)
pattern=re.compile(r'Select.*[Aa]lg|[Aa]lgName|selectAlg|DpuAll|Ccu.*All|AivAll|opExecuteConfig|[Aa]ccelerator|AlltoAll.*(success|time)|AllToAll.*(success|time)')
shown=0
for p in logs[:64]:
 if '20261207' not in p.name:continue
 matches=[]
 for line in p.read_text(errors='replace').splitlines():
  if pattern.search(line):
   item=line[:850]
   if item not in matches:matches.append(item)
  if len(matches)>=12:break
 if matches:
  print(json.dumps({'log':str(p),'evidence':matches}))
  shown+=1
 if shown>=3:break
print(json.dumps({'matching_log_files_shown':shown,'recent_log_count':len(logs)}))
if socket.gethostname()=='B01-CPU1':
 root=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test')
 candidates=list(root.rglob('*alltoall*.cc'))+list(root.rglob('*all_to_all*.cc'))+[root/'common/src/hccl_test_common.cc']
 for p in candidates:
  if not p.is_file():continue
  lines=p.read_text(errors='replace').splitlines()
  hits=[i for i,x in enumerate(lines) if re.search(r'EventElapsedTime|MPI_(Reduce|Allreduce)|aveg_time|check_result|malloc_kSize|sendcount|sendCount',x)]
  selected=set()
  for i in hits[:12]:selected.update(range(max(0,i-3),min(len(lines),i+5)))
  print(json.dumps({'source':str(p),'excerpts':[str(i+1)+': '+lines[i] for i in sorted(selected)]})[:10000])
PY
'''
cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-assessment','--connect-timeout','8','--timeout','60','-I','--','bash','-s']
r=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=85)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:26000],'stderr':r.stderr.decode('utf-8',errors='replace')[:500]}))
raise SystemExit(0 if r.returncode==0 else 3)
