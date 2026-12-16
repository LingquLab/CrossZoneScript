"""只读定位本次失败case、首个输出错误及各节点结束状态，不重跑测试。"""
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import base, OPTS
from tilexr_reduce1216 import OUTPUT

NODE = r'''import datetime,json,pathlib,re,subprocess as sp
root=pathlib.Path('/home/cyj/combine32-compare')
folder=root/case/('node'+str(node-65))
log=folder/'run.log'
lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
output_errors=[line[:450] for line in lines if 'OUTPUT_CHECK_FAILED' in line and not line.lstrip().startswith(('raise ','File '))]
errors=[line[:450] for line in lines if any(word in line for word in ('RuntimeError:','Error:','error:','AssertionError','Exception:')) and not line.lstrip().startswith(('File ','raise '))]
rounds=[]
for line in lines:
 if not line.startswith('{'):continue
 try:item=json.loads(line)
 except ValueError:continue
 if 'rank' in item and 'round' in item:
  rounds.append({k:item[k] for k in ('rank','round','bank','mismatch','nan','tail_mismatch') if k in item})
host=root/'logs'/(case+'-node'+str(node-65)+'.log')
timeline=[line[:250] for line in host.read_text(errors='replace').splitlines() if line.startswith(('Starting ','Finished '))] if host.is_file() else []
states=[]
for device in range(8):
 try:
  probe=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
  states.append('busy' if re.search(r'Process id\s*:\s*\d+',probe.stdout) else 'idle' if probe.returncode==0 and 'No process in device.' in probe.stdout else 'unknown')
 except sp.TimeoutExpired:states.append('unknown')
processes=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  args=(proc/'cmdline').read_bytes().decode(errors='replace').split('\0')
  if any(str(folder)==arg or case==arg for arg in args):
   processes.append(dict(pid=int(proc.name),comm=(proc/'comm').read_text().strip()))
 except OSError:pass
row=dict(node=node,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),case=case,
 inner_exit=(folder/'exit').read_text().strip() if (folder/'exit').is_file() else None,
 timeline=timeline,output_errors=output_errors[:12],other_errors=errors[:6],last_errors=errors[-3:],
 completed_rounds=len(rounds),rounds=rounds[:12],rank_files=len(list(folder.glob('rank[0-9][0-9].json'))),
 launch_markers=sum('COMBINE_ONLY_LAUNCH' in line for line in lines),device_states=states,
 task_processes=processes,temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))
print(json.dumps(row))
'''


def main():
    logs=sorted(OUTPUT.glob('benchmark-relay-*.log'))
    assert logs, 'MISSING_BENCHMARK_RECEIPT'
    failures=[]
    completed={}
    for path in logs:
        for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
            if not line.startswith('{'):continue
            row=json.loads(line)
            if row.get('ranks')==32:completed[row['case']]=row
            if row.get('stage')=='TILEXR_REDUCE_CASE_FAILED':failures.append(row)
    assert failures, 'NO_SAVED_CASE_FAILURE'
    failed=failures[-1]
    case=failed['case']
    assert '-tilexr1216-' in case
    print(json.dumps(dict(stage='TILEXR_REDUCE_FAILURE_IDENTITY',case=case,completed=list(completed.values()),
        nodes=[dict(node=row.get('node'),status=row.get('status'),exit_code=row.get('exit_code')) for row in failed['nodes']])),flush=True)
    compile(NODE,'<read-only-node-evidence>','exec')
    remote='import concurrent.futures as cf,json,subprocess as sp\nopts='+repr(OPTS)+'\nprogram='+repr(NODE)+'\ncase='+repr(case)+'\n'
    remote+='''def one(node):
 source='node='+str(node)+'\\ncase='+repr(case)+'\\n'+program
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c "import sys;exec(sys.stdin.read())"'],input=source,capture_output=True,text=True,timeout=110)
 return dict(node=node,exit_code=result.returncode,evidence=json.loads(result.stdout) if result.returncode==0 else dict(error='NODE_EVIDENCE_FAILED'))
with cf.ThreadPoolExecutor(max_workers=4) as pool:
 rows=list(pool.map(one,(65,66,67,68)))
for row in rows:print(json.dumps(row),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=remote,capture_output=True,text=True,timeout=140)
    (OUTPUT/'failure-diagnostic.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    assert result.returncode==0 and len(rows)==4 and all(row['exit_code']==0 for row in rows), 'READ_ONLY_EVIDENCE_FAILED'
    return 0


if __name__=='__main__':
    raise SystemExit(main())
