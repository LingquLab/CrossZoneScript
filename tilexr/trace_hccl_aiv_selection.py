import json,os,subprocess
from pathlib import Path
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote=r"""set -e
python3 - <<'PY'
import json,re,subprocess
from pathlib import Path
base=Path('/home/h30059441/tilexr-pr271-81bb1db4')
for pid in ('2069200','1808324'):
 files=list((base/'logs/plog').rglob('plog-'+pid+'_*.log'))
 for p in files:
  matches=[x[:1100] for x in p.read_text(errors='replace').splitlines() if re.search(r'Selector|selector|[Rr]oll[Bb]ack|[Ff]all[Bb]ack|AIV|AivAll|topoLevel|hostDpuOnly',x)]
  print(json.dumps({'log':str(p),'selection_evidence':matches[:32]}))
root='/home/l00988507/workspace/hccl-ain-roce-support'
def git(args):
 r=subprocess.run(['git','-C',root]+args,capture_output=True,text=True,timeout=20)
 return r.stdout if r.returncode==0 else 'UNAVAILABLE'
print(json.dumps({'reference_head':git(['rev-parse','HEAD']),'reference_history':git(['log','-12','--oneline'])}))
specs=[('src/ops/op_common/selector/selector_engine.cc',[(60,135),(240,320)]),('src/ops/all_to_all_v/selector/alltoall_auto_selector.cc',[(220,310)]),('src/ops/op_common/selector/auto_selector_base.cc',[]),('src/ops/all_to_all_v/algorithm/template/aiv/aiv_temp_all_to_all_mesh_1D.cc',[(35,120),(145,205)]),('src/ops/all_to_all_v/algorithm/executor/ins_v2_all_to_all_v_sole_executor.cc',[(770,800)])]
for path,ranges in specs:
 lines=git(['show','HEAD:'+path]).splitlines()
 if not ranges:
  hits=[i for i,x in enumerate(lines) if 'IsRollBackAiv' in x or 'TopoMatchAivAlltoAll' in x]
  ranges=[(max(1,i-3),min(len(lines),i+65)) for i in hits[:2]]
 selected=set()
 for a,b in ranges:selected.update(range(a-1,min(len(lines),b)))
 print(json.dumps({'reference_only':path,'excerpts':[str(i+1)+': '+lines[i] for i in sorted(selected)]}))
for path in ('src/ops/op_common/selector/cost_model.cc','src/ops/all_to_all_v/algorithm/executor/ins_v2_all_to_all_v_sole_executor.cc'):
 print(json.dumps({'reference_custom_change':path,'diff':git(['show','9d3dbca2','--',path])[:6000]}))
PY
"""
cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-primary','--connect-timeout','8','--timeout','100','-I','--','bash','-s']
r=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=125)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:44000],'stderr':r.stderr.decode('utf-8',errors='replace')[:500]}))
raise SystemExit(0 if r.returncode==0 else 3)
