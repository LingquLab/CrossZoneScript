"""只读检查 warm 采样失败的主错误、已完成用例和活动进程。"""
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import base
from tilexr_reduce1216 import OUTPUT


def main():
    for path in sorted(OUTPUT.glob('warm-benchmark-*.log'))[-3:]:
        summaries=[]
        for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
            if not line.startswith('{'):continue
            row=json.loads(line)
            summaries.append({key:row[key] for key in ('stage','error','detail','case','completed_runs') if key in row})
        print(json.dumps(dict(stage='SAVED_WARM_RELAY',file=path.name,events=summaries[-5:])),flush=True)
    program='''import json,pathlib,shlex,sys
root=pathlib.Path('/home/cyj/combine32-compare')
sys.path.insert(0,str(root/'tilexr1216/recipe'))
import controller
report=root/'tilexr1216/reports/warm-run01'
progress=report/'progress.json'
cold=report/'cold-validation-status.json'
original=root/'tilexr1216/reports/run01'
failure=original/'sentinel-32p-bs256-tilexr1216-correctness-mte-results.json'
nodes=json.loads(failure.read_text())
print(json.dumps(dict(stage='WARM_RECOVERY_STATE',report_exists=report.exists(),
 cold_status_exists=cold.exists(),completed=json.loads(progress.read_text()) if progress.exists() else [],
 first_failure_output_error_counts=[sum('OUTPUT_CHECK_FAILED' in line for line in row.get('diagnostics',[])) for row in nodes],
 controls_present=[dict(kind=kind,logs=sum((root/'tilexr1216/reports/packet-controls'/(kind+'-node'+str(node)+'.log')).exists() for node in (65,66,67,68))) for kind in ('oldcontrol','newcontrol')])),flush=True)
tokens=('tilexr1216_warm_controller.py','node_tilexr_reduce1216.py','node_tilexr1216_control.py')
active=[]
for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:
  argv=path.read_bytes().split(bytes([0]))
  if any(item.endswith(token.encode()) for item in argv for token in tokens):active.append(dict(pid=int(path.parent.name),entry=next(token for token in tokens if any(item.endswith(token.encode()) for item in argv))))
 except (OSError,StopIteration):pass
print(json.dumps(dict(stage='BASTION_TASK_PROCESSES',processes=active)),flush=True)
source="""import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
cases=[]
for folder in sorted(root.glob('*-32p-bs256-tilexr1216-*')):
 if 'correctness' in folder.name or 'packetdiag' in folder.name:continue
 for node in sorted(folder.glob('node[0-3]')):
  exit_file=node/'exit'
  cases.append(dict(case=folder.name,node=node.name,exit=exit_file.read_text().strip() if exit_file.exists() else None,rank_files=len(list(node.glob('rank[0-9][0-9].json')))))
tokens=('node_tilexr_reduce1216.py','node_tilexr1216_control.py')
active=[]
for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:
  argv=path.read_bytes().split(bytes([0]))
  if any(item.endswith(token.encode()) for item in argv for token in tokens):active.append(dict(pid=int(path.parent.name),entry=next(token for token in tokens if any(item.endswith(token.encode()) for item in argv))))
 except (OSError,StopIteration):pass
print(json.dumps(dict(cases=cases,processes=active)))
"""
def one(node):
 code,out,err=controller.remote(node,'python3 -c '+shlex.quote(source),timeout=35)
 rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 assert code==0 and len(rows)==1,'NODE_WARM_RECOVERY_FAILED'
 return dict(exit_code=code,**rows[0])
rows=controller.collect_parallel(one)
assert all(row['exit_code']==0 for row in rows),'WARM_RECOVERY_INCOMPLETE'
print(json.dumps(dict(stage='WARM_NODE_RECOVERY',nodes=rows)),flush=True)
'''
    compile(program,'<warm-read-only-recovery>','exec')
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=program,capture_output=True,text=True,timeout=90)
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    assert result.returncode==0 and len(rows)==3,'WARM_READ_ONLY_RECOVERY_FAILED'
    return 0


if __name__=='__main__':
    raise SystemExit(main())
